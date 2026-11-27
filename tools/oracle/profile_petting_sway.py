"""离屏测量摸摸主循环：物理、40 Hz 轮廓命中、30 Hz 绘制和输入蒙版

读取角色副本，不启动桌宠或改写用户设置；耗时不含资源加载和预热
"""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
import argparse
from collections import defaultdict
import cProfile
from dataclasses import replace
import json
from pathlib import Path
import pstats
import statistics
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication
from rw_creature_pet.config import AppConfig
from rw_creature_pet.shared.geometry import Vec2
from rw_creature_pet.shared.atlas import Atlas, extract_atlas
from rw_creature_pet.presets.profile import load_profile, apply_profile
from rw_creature_pet.oracle.scene import OracleScene
from rw_creature_pet.oracle.graphics.render import OracleRenderer
from rw_creature_pet.oracle.interaction.input import PuppetHitMap
from rw_creature_pet.oracle.pearls.glyphs import load_pearl_glyphs


def summarize(values):
    values = sorted(values)
    return dict(mean_ms=statistics.mean(values)*1000,
                p95_ms=values[int((len(values)-1)*.95)]*1000, max_ms=max(values)*1000)


def run(config, atlas, args, *, enabled, label):
    s = OracleScene(replace(config.oracle, world_width=1920/args.scale, world_height=1080/args.scale))
    s.mouse_reaction.configure(s, replace(config.interaction, hover_probability=0, petting_seconds=.1,
                                         petting_sway_enabled=enabled))
    s.appearance.petting_sway.random.seed(8)
    r = OracleRenderer(atlas, config.oracle.active_colors,
                       glyphs=load_pearl_glyphs(config.game_dir, atlas.root))
    hit = PuppetHitMap()
    image = QImage(1920, 1080, QImage.Format.Format_ARGB32_Premultiplied)
    for _ in range(1000):
        s.step()
    timings = defaultdict(list)

    def tick(i, record):
        start = perf_counter()
        pointer = s.appearance.head.position+Vec2(-1 if i % 2 else 1, 0)
        inside = hit.contains(r, s, pointer, raster_scale=args.scale, displayed=True)
        end = perf_counter()
        s.mouse_reaction.sample_input(pointer, inside=inside, motion_pointer=Vec2(-2 if i % 2 else 2, 0))
        s.step()
        sim_end = perf_counter()
        if record:
            timings['hit_test'].append(end-start)
            timings['simulation'].append(sim_end-end)
        if i % 4 != 2:
            alpha = (1/3, 2/3, 0., 0.)[i % 4]
            image.fill(0)
            p = QPainter(image)
            try:
                p.scale(args.scale, args.scale)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                r.draw(p, s, alpha, raster_scale=args.scale)
            finally:
                p.end()
            draw_end = perf_counter()
            value = hit.remember_displayed(r, s, alpha, raster_scale=args.scale)
            if not args.no_input_window:
                value.region(args.scale, Vec2())
            if record:
                timings['draw'].append(draw_end-sim_end)
                timings['input_mask'].append(perf_counter()-draw_end)
    for i in range(48):
        tick(i, False)
    for i in range(args.ticks):
        tick(i, True)
    stats = {name:summarize(times) for name,times in timings.items()}
    stats['work_ms_per_second'] = sum(stats[k]['mean_ms']*hz for k,hz in
                                    [('hit_test',40),('simulation',40),('draw',30),('input_mask',30)])
    stats['petting_active'] = s.mouse_reaction.petting.active
    stats['sway_degrees'] = config.interaction.petting_sway_degrees
    stats['physics_backend'] = s.config.physics_backend
    print(label, json.dumps(stats), flush=True)
    if args.profile and enabled:
        profile = cProfile.Profile()
        profile.enable()
        for i in range(args.profile):
            tick(i, False)
        profile.disable()
        with (args.output/(label+'.txt')).open('w', encoding='utf-8') as stream:
            pstats.Stats(profile, stream=stream).strip_dirs().sort_stats('cumulative').print_stats(60)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile-file', type=Path)
    parser.add_argument('--ticks', type=int, default=80)
    parser.add_argument('--profile', type=int, default=24)
    parser.add_argument('--scale', type=float, default=1.)
    parser.add_argument('--no-input-window', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT/'artifacts/petting-performance')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    config = AppConfig.load(ROOT/'config.toml')
    if args.profile_file:
        config = apply_profile(config, load_profile(args.profile_file), args.output/'images')
    atlas = Atlas(extract_atlas(config.game_dir))
    result = {name:run(config, atlas, args, enabled=enabled, label=name)
              for name,enabled in (('petting_only',False),('petting_sway',True))}
    (args.output/'timings.json').write_text(json.dumps(result, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
