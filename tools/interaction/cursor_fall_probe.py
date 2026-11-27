"""独立光标下落验证；默认仅模拟，--live 才在倒计时后接管真实光标"""
import argparse
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
import random
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from rw_creature_pet.interaction.cursor_fall import CursorFallConfig, CursorFallPath
from rw_creature_pet.shared.geometry import Bounds, Vec2


def run_worker(config, *, verify_input=False, cancel_after=None):
    request = {'config': asdict(config), 'verify_input': verify_input, 'cancel_after': cancel_after}
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    child = subprocess.Popen([sys.executable, '-X', 'utf8', str(Path(__file__).resolve()), '--worker'],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', creationflags=flags)
    try:
        output, errors = child.communicate(json.dumps(request), timeout=config.maximum_seconds+1.5)
        if child.returncode:
            return {'status': 'worker_error', 'error': errors.strip(), 'returncode': child.returncode}
        return json.loads(output)
    except subprocess.TimeoutExpired:
        child.kill()
        child.communicate()
        return {'status': 'watchdog_terminated', 'error': 'Worker exceeded the independent deadline'}
    except BaseException:
        if child.poll() is None:
            child.kill()
        child.communicate()
        raise


def simulate(config):
    result = []
    for width, height in ((1920, 1080), (2560, 1440), (3840, 2160), (1080, 1920)):
        screen = Bounds(0, 0, width, height)
        work = Bounds(0, 0, width, round(height*.96))
        path = CursorFallPath(screen, work, Vec2(width*.5, height*.25), config)
        result.append({'resolution': [width, height], 'landing_seconds': path.landing_seconds,
                       'bounce_height': path.bounce_height, 'bounce_seconds': path.bounce_seconds,
                       'settled_seconds': path.settled_seconds,
                       'duration': path.duration,
                       'positions_at_seconds': {str(t): asdict(path.sample(t)) for t in (0, .25, .5, .75, 1., 2.)}})
    return {'status': 'simulation', 'config': asdict(config), 'screens': result}


def save_report(report):
    directory = ROOT/'artifacts/cursor-fall'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory/f'{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:8]}.json'
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    return path


def horizontal_velocity(speed, direction=None):
    if direction is None:
        return speed  # 未指定方向时沿用原有正负号用法
    if speed < 0:
        raise ValueError('指定 --horizontal-direction 时，--horizontal-speed 请使用非负数')
    if direction == 'random':
        direction = random.choice(('left', 'right'))
    return -speed if direction == 'left' else speed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', help='倒计时后测试真实光标')
    parser.add_argument('--countdown', type=int, default=5, choices=range(3, 11), metavar='3..10')
    parser.add_argument('--verify-input', action='store_true', help='额外验证外来移动被拦截、结束后移动恢复')
    parser.add_argument('--cancel-after', type=float, help='开始后在指定秒数主动取消，用于验证恢复')
    parser.add_argument('--horizontal-direction', choices=('left', 'right', 'random'),
                        help='水平抛出方向；random 每次测试开始时等概率选择左右')
    parser.add_argument('--horizontal-speed', type=float, default=1,
                        help='水平速度大小，0～1 屏幕高度 / 秒；未指定方向时也可用负数向左')
    parser.add_argument('--downward-speed', type=float, default=0, help='屏幕高度 / 秒')
    parser.add_argument('--gravity', type=float, default=10, help='屏幕高度 / 秒²')
    parser.add_argument('--bounce-height', type=float, default=.1,
                        help='一次反弹的最高高度，占屏幕高度的比例，0～0.2；默认 0.025，0 关闭')
    parser.add_argument('--rest-seconds', type=float, default=1.25)
    parser.add_argument('--maximum-seconds', type=float, default=3.)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        from rw_creature_pet.interaction.windows_cursor_fall import WindowsCursor
        request = json.load(sys.stdin)
        report = WindowsCursor().run(CursorFallConfig(**request['config']),
                    verify_input=request['verify_input'], cancel_after=request['cancel_after'])
        print(json.dumps(report))
        return 0
    try:
        config = CursorFallConfig(
            horizontal_speed=horizontal_velocity(args.horizontal_speed, args.horizontal_direction),
            downward_speed=args.downward_speed, gravity=args.gravity,
            rest_seconds=args.rest_seconds, maximum_seconds=args.maximum_seconds,
            bounce_height=args.bounce_height)
        if args.cancel_after is not None and not 0 <= args.cancel_after <= config.maximum_seconds:
            parser.error('--cancel-after 必须在 0 和 --maximum-seconds 之间')
        direction = '向左' if config.horizontal_speed < 0 else '向右' if config.horizontal_speed > 0 else '无水平位移'
        print(f'水平抛出：{direction}，{abs(config.horizontal_speed):g} 屏幕高度 / 秒', flush=True)
        if not args.live:
            report = simulate(config)
            print('仅模拟，不读取或接管真实光标')
            for screen in report['screens']:
                print(f"{screen['resolution']}: 首次落地 {screen['landing_seconds']:.3f} s，"
                      f"反弹结束 {screen['settled_seconds']:.3f} s，恢复 {screen['duration']:.3f} s")
        else:
            from rw_creature_pet.interaction.windows_cursor_fall import WindowsCursor
            observer = WindowsCursor()
            print('请将光标放到工作区上方，松开鼠标按键；接管期间可移动鼠标检查拦截效果', flush=True)
            print('Esc、任意鼠标键或滚轮立即结束；结束后光标留在落点，不回跳', flush=True)
            for remaining in range(args.countdown, 0, -1):
                print(f'{remaining} 秒后开始', flush=True)
                deadline = time.monotonic()+1
                while time.monotonic() < deadline:
                    if observer.escape():
                        print('已取消倒计时')
                        return 0
                    time.sleep(.05)
            report = run_worker(config, verify_input=args.verify_input, cancel_after=args.cancel_after)
            print(json.dumps({k: v for k, v in report.items() if k not in ('samples', 'config')},
                             ensure_ascii=False, indent=2))
        print(f'记录：{save_report(report)}')
        return 0 if report['status'] in ('simulation', 'completed', 'escape', 'cancelled',
                                        'mouse_button_or_wheel', 'timeout') else 1
    except KeyboardInterrupt:
        print('已中止，接管子进程已结束')
        return 130
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
