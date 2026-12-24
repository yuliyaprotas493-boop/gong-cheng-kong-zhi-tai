"""Validate 09 copy anchors and 02 checklist. Optional loopback keyboard replay."""
import argparse
import importlib.util
import os
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs/field'
MARKERS = {'总览': '.cd-action', '沟通': '需要你处理', '任务': '任务依赖',
           '动态': '当前执行情况', '更多': '我对你的了解'}
SOURCES = {'src/GoalControls.tsx': {'OwnerConsole'},
           'src/ui/DeskPanels.tsx': {'DeskPanels'},
           'src/ui/GoalBrief.tsx': {'GoalBrief', 'GoalInbox', 'Pending'},
           'src/goalTransport.ts': {'interruptedResponse'}}


def check(condition, note):
    if not condition:
        raise ValueError(note)


def rows(path, fields):
    lines = [s for s in path.read_text().splitlines() if s.startswith('|')]
    for line in lines[2:]:
        parts = [s.strip() for s in line.strip('|').split('|')]
        check(len(parts) == fields and all(parts), f'{path.name} {parts[0]} missing field')
        yield parts


def check_copy():
    order = list(MARKERS)
    pages = [p for p in order[:4] for _ in range(5)] + [order[-1]] * 10
    pages.extend(p for p in order for _ in range(2))
    states = ['加载', '无数据', '失败', '权限变化', '成功']
    categories = states * 4 + [s for s in states for _ in range(2)] + states[3:] * 5
    for batch in (1, 2):
        table = DOCS / 'copy' / f'copy-suggestions-{batch:02}.md'
        data = list(rows(table, 12))
        check(len(data) == 20, table.name)
        for i, row in enumerate(data, (batch-1)*20):
            code, page, state, location, _, phrase = row[:6]
            check([code, page, state] == [f'C{i+1:02}', pages[i], categories[i]], code)
            if code in ("C02", "C24"):
                check("异常夹具" in row[4], code)
            if code == "C20":
                check(phrase == "外部是否停止尚未核实。" and
                      "remoteStopped=False" in (ROOT/"backend/orca/owner_brief.py").read_text(),
                      "recheck actual remote stop evidence")
            path, symbol = location.split(':')
            check(symbol in SOURCES.get(path, set()), f'{code} unexpected source')
            current = None
            found = []
            for n, line in enumerate((ROOT/path).read_text().splitlines(), 1):
                declaration = re.match(r'^(?:export )?function (\w+)\(', line)
                if declaration:
                    current = declaration.group(1)
                # Match a complete quoted literal, JSX text or a rendered
                # variable prefix. A shortened substring must not pass.
                literal = f'"{phrase}"' in line or f'>{phrase}<' in line or f'>{phrase} {{' in line
                if current == symbol and literal:
                    if phrase in {"项目或授权已变更，请重新连接。", "连接密钥不匹配，请重新连接。"} and "[401,403,412]" not in line:
                        continue
                    if phrase == "已过期，请刷新核对。" and "closed?" not in line:
                        continue
                    if phrase == '正在读取…' and '这一页数据读取失败' not in line:
                        continue
                    found.append(n)
            check(len(found) == 1, f'{code} stale or ambiguous copy in {location}')
            print(f'{code} {page} {state} {path}:{found[0]} {phrase}')


def check_walk():
    data = list(rows(DOCS / 'usability/checklist.md', 8))
    expected = [(f'G-{i:02}', '通用（五入口）') for i in range(1, 17)]
    for letter, page in zip('ZCTDM', MARKERS):
        expected.extend((f'{letter}-{i:02}', page) for i in range(1, 7))
    check([(row[0], row[1]) for row in data] == expected, '02 checklist ID/order mismatch')
    for code, page, size, *items in data:
        check(size == '390x844；1440x900', code)
        if code.endswith('-01') and page in MARKERS:
            check(MARKERS[page] in items[1], code)
    for path, phrase in (("src/ui/GoalWorkspace.tsx", "连接待核对 · 上次记录"),
                         ("src/ui/IntentPreview.tsx", "原文要求先确认或审批，不能直接登记执行。请在获准后重新核对任务和授权。")):
        check(phrase in (ROOT/path).read_text(), f"update supplementary copy for {path}")
    print('02 structure only: 46 checks; 09 current copy: 40 source matches')


def keyboard():
    # Reuse the existing authenticated fixture, isolating focus checks from the real host.
    from playwright.sync_api import sync_playwright, expect
    spec = importlib.util.spec_from_file_location('desk', ROOT/'scripts/test-company-desk-browser.py')
    desk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(desk)
    original = desk.capture
    seen = []

    def capture(page, name):
        original(page, name)
        if name not in MARKERS:
            return
        width = page.viewport_size['width']
        nav = page.get_by_role('navigation', name='主导航')
        buttons = nav.get_by_role('button')
        expect(buttons).to_have_count(5)
        start = list(MARKERS).index(name)
        buttons.nth(start).focus()
        for step in range(1, 6):
            page.keyboard.press('ArrowRight')
            target = buttons.nth((start + step) % 5)
            expect(target).to_be_focused()
            expect(target).to_be_in_viewport(ratio=1)
            expect(buttons.nth(start)).to_have_attribute('aria-current', 'page')
        seen.append((width, name))

    desk.capture = capture
    with sync_playwright() as play:
        browser = play.chromium.launch(executable_path=os.getenv('CHROMIUM_PATH') or shutil.which('chromium'))
        try:
            for dims in ((390, 844), (1440, 900)):
                desk.exercise(browser, *dims)
        finally:
            browser.close()
    check(seen == [(w, name) for w in (390, 1440) for name in MARKERS], 'missing keyboard run')
    print('02 keyboard replay: 50 focus transitions in 10 views')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser', action='store_true', help='Requires a current dist build and Chromium')
    args = parser.parse_args()
    check_copy()
    check_walk()
    if args.browser:
        keyboard()
