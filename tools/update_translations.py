"""同步声明式 Qt 表单的中文原文到 TS；翻译完成后用 Qt lrelease 编译。"""
import argparse
import ast
from pathlib import Path
import shutil
import string
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT/'rw_creature_pet'
CATALOG = PACKAGE/'translations/en.ts'
CONTEXT = 'BellPet'
FILES = ('oracle/ui/settings.py', 'oracle/ui/toolbar.py', 'oracle/ui/desktop.py', 'oracle/ui/space.py',
         'oracle/ui/character_menu.py',
         'oracle/ui/behavior_settings.py', 'oracle/ui/behavior_styles.py',
         'oracle/ui/number_range.py',
         'oracle/ui/behavior_proportions.py',
         'oracle/ui/resource_settings.py', 'oracle/ui/game_detection.py',
         'oracle/ui/daily_activity_settings.py', 'oracle/behavior_config.py',
         'oracle/ui/drift_settings.py', 'oracle/drift_config.py',
         'oracle/ui/mouse_settings.py', 'oracle/mouse_avoidance_config.py',
         'oracle/ui/drag_settings.py', 'oracle/drag_reaction_config.py', 'oracle/ui/reading_settings.py',
         'oracle/ui/drag_expression_settings.py', 'oracle/drag_expression_config.py',
         'oracle/ui/cursor_strike_settings.py',
         'oracle/ui/outfit_settings.py', 'oracle/outfit_config.py',
         'oracle/ui/cape_settings.py', 'oracle/cape_config.py',
         'oracle/ui/appearance_presets.py', 'presets/appearance.py', 'presets/library.py',
         'oracle/ui/preset_panel.py', 'oracle/ui/profile_presets.py', 'presets/common.py',
         'presets/profile.py', 'presets/profile_library.py', 'presets/startup.py',
         'presets/workspace.py', 'presets/migration.py',
         'presets/sharing.py',
         'oracle/ui/preset_dialogs.py', 'oracle/ui/preset_workflow.py',
         'oracle/ui/preset_controls.py', 'presets/personal.py',
         'oracle/ui/face_editor.py', 'oracle/ui/face_preview.py', 'oracle/face_config.py',
         'oracle/ui/ear_editor.py', 'oracle/ear_config.py',
         'oracle/ui/eye_editor.py', 'oracle/eye_config.py',
         'oracle/ui/soft_part_editor.py', 'oracle/soft_part_config.py',
         'oracle/ui/clothing_editor.py', 'oracle/clothing_config.py',
         'oracle/ui/voice_selector.py', 'oracle/audio/custom.py',
         'oracle/graphics/face_assets.py',
         'config.py', 'oracle/config.py', 'overseer/config.py', 'interaction/config.py',
         'settings_store.py', 'shared/atlas.py', 'ui_config.py', 'overseer/events.py')
UNTRANSLATED = {'中文', '语言/language', ' - 独立调试；关闭窗口返回桌宠'}


def sources():
    result = {}
    for filename in (*FILES, 'app.py'):
        tree = ast.parse((PACKAGE/filename).read_text(encoding='utf-8'))
        excluded = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)
                    and isinstance(n.value, ast.Constant)}
        excluded.update(id(part) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for part in n.values)
        nodes = ast.walk(tree) if filename != 'app.py' else (
            arg for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id == 'tr' for arg in n.args)
        for node in nodes:
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in excluded
                    and node.value not in UNTRANSLATED and any('\u4e00' <= c <= '\u9fff' for c in node.value)):
                result.setdefault(node.value, []).append((filename, node.lineno))
    # 只抽取清单中面向用户的提示，不把 missing/check 等维护说明送入翻译
    resource_file = 'resources/catalog.toml'
    resource_text = (PACKAGE/resource_file).read_text(encoding='utf-8')
    catalog = tomllib.loads(resource_text)
    for resource in (*catalog['resources'].values(), *catalog['settings'].values()):
        for key in ('unavailable_message', 'recovery_hint', 'unavailable_label'):
            if text := resource.get(key):
                line = next((i for i, value in enumerate(resource_text.splitlines(), 1)
                             if value.startswith(key+' = ') and text in value), 1)
                result.setdefault(text, []).append((resource_file, line))
    return result


def placeholders(text):
    return sorted((field, spec, conversion) for _, field, spec, conversion in string.Formatter().parse(text)
                  if field is not None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='检查缺少的译文和占位符，不修改文件')
    parser.add_argument('--compile', action='store_true', help='检查完成后编译 en.qm')
    args = parser.parse_args()
    prior = ET.parse(CATALOG).getroot() if CATALOG.exists() else ET.Element('TS')
    contexts = [context.findtext('name') for context in prior.findall('context')]
    if args.check and contexts != [CONTEXT]:
        print(f'{CATALOG.name}: expected translation context {CONTEXT!r}, found {contexts!r}', file=sys.stderr)
        return 1
    translations = {m.findtext('source'): m.findtext('translation', '') for m in prior.findall('./context/message')}
    required = sources()
    missing = [source for source in required if not translations.get(source)]
    mismatched = [source for source in required if translations.get(source)
                  and placeholders(source) != placeholders(translations[source])]
    if not args.check:
        root = ET.Element('TS', version='2.1', language='en_US', sourcelanguage='zh_CN')
        context = ET.SubElement(root, 'context')
        ET.SubElement(context, 'name').text = CONTEXT
        for source, locations in sorted(required.items()):
            message = ET.SubElement(context, 'message')
            for filename, line in locations:
                ET.SubElement(message, 'location', filename='../'+filename, line=str(line))
            ET.SubElement(message, 'source').text = source
            translation = ET.SubElement(message, 'translation')
            translation.text = translations.get(source, '')
            if not translation.text:
                translation.set('type', 'unfinished')
        ET.indent(root, space='  ')
        CATALOG.parent.mkdir(parents=True, exist_ok=True)
        CATALOG.write_bytes(ET.tostring(root, encoding='utf-8', xml_declaration=True)+b'\n')
    if missing or mismatched:
        print(f'Missing translations: {len(missing)}; mismatched placeholders: {len(mismatched)}')
        for source in missing+mismatched:
            print(source)
        return 1
    if args.compile:
        compiler = shutil.which('pyside6-lrelease') or str(Path(sys.executable).parent/'Scripts/pyside6-lrelease.exe')
        subprocess.run([compiler, str(CATALOG), '-qm', str(CATALOG.with_suffix('.qm'))], check=True)
    print(f'Translations checked: {len(required)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
