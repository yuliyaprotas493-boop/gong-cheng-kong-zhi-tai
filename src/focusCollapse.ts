// 折叠区/条件渲染面板收起且焦点正落在内部时，inert 或卸载会把焦点打回
// body（焦点环消失、读屏位置丢失；Safari 点按钮不聚焦、程序化收起都会
// 触发，真渲染11/12/13 三档实测）。收起前先把焦点还给该面板的触发钮，
// Tab 序从触发钮续行。校验收紧为目标面板 contains（真渲染12）：焦点在
// A 区、收起 B 区时不抢焦；焦点不在目标区内时不动。无 toggle 时按焦点
// 所在折叠区还焦（手风琴开 B 关 A、退出编辑收起分组）。editExit 时焦点
// 在仅编辑态存在的控件（[data-edit-only]，如置顶/总指挥编辑行）里，
// 卸载前还给编辑开关。条件渲染面板以 [data-collapse-panel] 标记（真渲染
// 13：表情更多行/搜索框/快捷面板/文件详情/派人面板等），与 obs-collapse
// 同口径；触发钮带 aria-controls 时优先按 id 定位面板（房间 fold）。
const COLLAPSE_SEL = ".obs-collapse, .approve-expand, [data-collapse-panel]";

// 触发钮自身卸载兜底链（真渲染14，承13残余）：收起同批把触发钮也卸载
// （换钮、整行被数据刷新移除、菜单原焦点已没）时，刚还给触发钮的焦点
// 仍会掉 body。还焦前先捕获同作用域最近可聚焦候选（作用域由近及远、
// 域内触发钮之后优先、再之前最近，排除待卸载面板子树），延迟双 rAF +
// 320ms 复查：仅当触发钮已断开、且焦点已掉 body 或仍困在待卸载面板内
// 才走兜底链（候选逐个验 connected/可见/未禁用/inert）；焦点已被用户或
// 其它动作移走时绝不抢。候选全没了再落标题、主区（tabindex=-1 接焦）。
const FOCUSABLE_SEL =
  'a[href],button,input,select,textarea,summary,[tabindex]:not([tabindex="-1"])';

function usableFocus(el: HTMLElement): boolean {
  if (
    !el.isConnected ||
    el.tabIndex < 0 ||
    (el as HTMLButtonElement).disabled ||
    el.closest('[hidden],[inert],[aria-hidden="true"]') ||
    el.getClientRects().length === 0
  ) {
    return false;
  }
  const style = getComputedStyle(el);
  return style.display !== "none" && style.visibility !== "hidden";
}

function captureFallbacks(
  anchor: HTMLElement,
  excludeRoots: readonly (Element | null | undefined)[],
): HTMLElement[] {
  const excluded = (el: Element) =>
    el === anchor ||
    excludeRoots.some((root) => root && (root === el || root.contains(el)));
  const out: HTMLElement[] = [];
  let scope: HTMLElement | null = anchor.parentElement;
  while (scope && out.length < 8) {
    const inScope = [...scope.querySelectorAll<HTMLElement>(FOCUSABLE_SEL)]
      .filter((el) => !excluded(el) && usableFocus(el));
    const following = inScope.filter(
      (el) =>
        anchor.compareDocumentPosition(el) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    );
    const preceding = inScope
      .filter((el) => !following.includes(el))
      .reverse();
    for (const el of [...following, ...preceding]) {
      if (!out.includes(el)) out.push(el);
      if (out.length >= 8) break;
    }
    if (scope === document.body) break;
    scope = scope.parentElement;
  }
  return out;
}

function focusHeadingOrMain(): boolean {
  // 逐个试：隐藏标题（390 onescreen 的 sr-only/未渲染标题）focus() 无效，
  // 不能停在第一个命中上，须落到可见标题或主区本身（真渲染14 三档实测）。
  const targets = [
    ...document.querySelectorAll<HTMLElement>(
      'main h1, main h2, h1, h2, main, [role="main"]',
    ),
  ];
  for (const target of targets) {
    if (!target.isConnected || target.getClientRects().length === 0) continue;
    if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
    target.focus({ preventScroll: true });
    if (document.activeElement === target) return true;
  }
  return false;
}

export function focusWithUnmountFallback(
  anchor: HTMLElement,
  excludeRoots: readonly (Element | null | undefined)[] = [],
  opts?: { anchorGone?: boolean },
) {
  const candidates = captureFallbacks(anchor, excludeRoots);
  if (anchor.isConnected && anchor !== document.body) {
    anchor.focus({ preventScroll: true });
  }
  let done = false;
  const check = () => {
    if (done) return;
    // 触发钮还在（且非已卸载借容器为锚）时不动，等复查窗结束自然失效。
    if (anchor.isConnected && !opts?.anchorGone) return;
    const ae = document.activeElement;
    const stranded =
      !ae ||
      ae === document.body ||
      ae === document.documentElement ||
      excludeRoots.some((root) => root && ae instanceof Node && root.contains(ae));
    if (!stranded) {
      done = true; // 焦点已被移走，不抢
      return;
    }
    done = true;
    for (const cand of candidates) {
      if (!usableFocus(cand)) continue;
      cand.focus({ preventScroll: true });
      if (document.activeElement === cand) return;
    }
    focusHeadingOrMain();
  };
  requestAnimationFrame(() => requestAnimationFrame(check));
  setTimeout(check, 320);
}

function collapseForToggle(toggle: HTMLElement): HTMLElement | null {
  const controls = toggle.getAttribute("aria-controls");
  if (controls) {
    const byId = document.getElementById(controls);
    if (byId) return byId;
  }
  // 触发钮与折叠区同形：钮的后续兄弟，或钮父级（粘性头）的后续兄弟，
  // 或钮父级内的直接子折叠区（ActivityRow）。只认第一个折叠区。
  for (let el = toggle.nextElementSibling; el; el = el.nextElementSibling) {
    if (el.matches(COLLAPSE_SEL)) return el as HTMLElement;
  }
  const parent = toggle.parentElement;
  for (let el = parent?.nextElementSibling; el; el = el.nextElementSibling) {
    if (el.matches(COLLAPSE_SEL)) return el as HTMLElement;
  }
  return parent?.querySelector<HTMLElement>(`:scope > ${COLLAPSE_SEL}`) ?? null;
}

function triggerOfCollapse(collapse: Element): HTMLElement | null {
  // 面板父级内第一个 aria-expanded 钮通常即其触发钮（钮在面板之前）。
  return (
    collapse.parentElement?.querySelector<HTMLElement>(
      "button[aria-expanded]",
    ) ?? null
  );
}

// target 缺失回退（真渲染13 硬化，刑部12 残余）：结构变更使兄弟扫描找不到
// 目标面板时，只在焦点确实位于待卸载子树内才还焦，不重新引入抢焦——
// 焦点在另一个折叠区（其触发钮不是本钮）时不动；焦点在触发钮的父/祖父
// 作用域内且该作用域只有一个 aria-expanded 钮（即本钮）时，认定焦点在
// 本面板作用域内，还给本钮。
function fallbackWhenTargetMissing(toggle: HTMLElement, ae: HTMLElement) {
  const collapse = ae.closest(COLLAPSE_SEL);
  if (collapse) {
    if (triggerOfCollapse(collapse) === toggle) {
      focusWithUnmountFallback(toggle, [collapse]);
    }
    return;
  }
  let scope = toggle.parentElement;
  for (let depth = 0; scope && depth < 2; depth += 1) {
    if (scope.contains(ae)) {
      const expanded = scope.querySelectorAll("button[aria-expanded]");
      if (expanded.length === 1 && expanded[0] === toggle) {
        focusWithUnmountFallback(toggle);
        return;
      }
    }
    scope = scope.parentElement;
  }
}

export function returnFocusFromCollapse(
  toggle?: HTMLElement | null,
  opts?: { editExit?: boolean },
) {
  const ae = document.activeElement;
  if (!(ae instanceof HTMLElement) || ae === toggle || !ae.isConnected) return;
  if (toggle) {
    const target = collapseForToggle(toggle);
    if (target?.contains(ae)) {
      focusWithUnmountFallback(toggle, [target]);
      return;
    }
    if (opts?.editExit) {
      // 退出编辑同时收起全部分组并卸载编辑控件：焦点在任一折叠区内
      // 还给该区触发钮（与真渲染11 口径一致），在编辑行/编辑面板内
      // 还给编辑开关；其余位置（聊天输入等）不抢。
      const collapse = ae.closest(COLLAPSE_SEL);
      const collapseToggle = collapse ? triggerOfCollapse(collapse) : null;
      if (collapse && collapseToggle && collapseToggle !== toggle) {
        focusWithUnmountFallback(collapseToggle, [collapse]);
      } else if (ae.closest("[data-edit-only]")) {
        focusWithUnmountFallback(toggle);
      }
      return;
    }
    if (!target) fallbackWhenTargetMissing(toggle, ae);
    return;
  }
  const collapse = ae.closest(COLLAPSE_SEL);
  if (!collapse) return;
  const trigger = triggerOfCollapse(collapse);
  if (trigger) focusWithUnmountFallback(trigger, [collapse]);
}

// 显式容器版（真渲染13）：portal 菜单/弹层（拉群选择器、侧边大菜单、
// 房间 @ 名单、输入区快捷面板）与触发钮不在同一子树，兄弟扫描够不着；
// 关闭前若焦点在容器内，还给触发钮。焦点在容器外不动，不抢焦。
export function returnFocusIfInside(
  trigger: HTMLElement | null | undefined,
  container: HTMLElement | null | undefined,
) {
  const ae = document.activeElement;
  if (
    !(ae instanceof HTMLElement) ||
    !trigger ||
    !container ||
    ae === trigger ||
    !container.contains(ae)
  ) {
    return;
  }
  // 触发钮已卸载时以容器为锚走兜底链（候选排除容器子树）。
  focusWithUnmountFallback(
    trigger.isConnected ? trigger : container,
    [container],
    { anchorGone: !trigger.isConnected },
  );
}

// 列表展开收起版（真渲染13）：展开后多出的行在收起时卸载，焦点落在
// 第 keep 个子项之后才还给触发钮；焦点在保留行内（收起后仍在）不动。
export function returnFocusFromListCollapse(
  toggle: HTMLElement,
  container: HTMLElement | null | undefined,
  keep: number,
) {
  const ae = document.activeElement;
  if (
    !(ae instanceof HTMLElement) ||
    !container ||
    ae === toggle ||
    !container.contains(ae)
  ) {
    return;
  }
  const child = [...container.children].find((el) => el.contains(ae));
  if (child && [...container.children].indexOf(child) >= keep) {
    // 将卸载行（第 keep 个子项之后）整行排除出兜底候选（真渲染15，刑部14
    // 残余②）：此前只靠落焦时 usableFocus 滤已卸载者，但候选上限 8 会被
    // 将卸载行占满（stuck 12 人 keep=3、Honors 16 人 keep=10 三档实测
    // 触发钮卸载后落主区 MAIN 而非最近保留行），过滤须在捕获取 8 之前。
    // stuck 的触发钮本身是容器末子项，排除含触发钮的子项免误排。
    const unmounting = [...container.children]
      .slice(keep)
      .filter((el) => !el.contains(toggle));
    focusWithUnmountFallback(toggle.isConnected ? toggle : container, unmounting, {
      anchorGone: !toggle.isConnected,
    });
  }
}
