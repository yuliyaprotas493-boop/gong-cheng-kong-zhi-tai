export type GoalSpend =
  | {state: "empty" | "unavailable"}
  | {
      state: "recorded"
      unit: "CNY" | "USD" | "CREDIT"
      pendingCount: number
      heldMicros: string
      settledCount: number
      spentMicros: string | null
    }

type Progress = {
  steps: readonly unknown[]
  status: {dispatchCount: number; budget?: GoalSpend}
  maxDispatches: number
  expiresAt: number
  lanes: number
  bounds: string
  acceptance: string
  autoReview: boolean
  repairLimit: number
  delegated?: boolean
  replanLimit: number
  subscription: boolean
}

const units = {CNY: "元", USD: "美元", CREDIT: "额度"}

// Preserve invoice precision, including amounts above Number.MAX_SAFE_INTEGER.
export function formatMicros(value: string, unit: keyof typeof units) {
  if (typeof value !== "string" || !/^(0|[1-9][0-9]{0,18})$/.test(value)
    || !Object.prototype.hasOwnProperty.call(units, unit)) return null
  const digits = value.padStart(7, "0")
  const fraction = digits.slice(-6).replace(/0+$/, "")
  return digits.slice(0, -6) + (fraction ? "." + fraction : "") + " " + units[unit]
}

export function GoalCosts({budget}: {budget?: GoalSpend}) {
  if (budget == null) return null
  if (budget.state === "empty") return <p>本目标暂无费用记录。</p>
  const unavailable = <p role="status">费用记录暂时无法核对。</p>
  if (budget.state !== "recorded") return unavailable
  const {pendingCount, heldMicros, settledCount, spentMicros, unit} = budget
  const held = formatMicros(heldMicros, unit)
  const spent = spentMicros === null ? null : formatMicros(spentMicros, unit)
  if (![pendingCount, settledCount].every(n => Number.isSafeInteger(n) && n >= 0)
    || !held || (pendingCount === 0) !== (heldMicros === "0")
    || (settledCount > 0 ? !spent : spentMicros !== null)
    || pendingCount + settledCount === 0) return unavailable
  return <div aria-label="本目标费用" role="group">
    {settledCount > 0 && <p>已核账 {spent} · {settledCount} 笔</p>}
    {pendingCount > 0 && <p>待核账 {pendingCount} 笔 · 已预留 {held}</p>}
    <small>仅统计本目标已登记的调用。预留额会在核账后按实际用量调整。</small>
  </div>
}

export function GoalProgress({detail: d, accepted}: {detail: Progress; accepted: number}) {
  const total = d.steps.length
  const percent = total ? Math.round(accepted / total * 100) : 0
  return <>
    <progress aria-label="已审步骤进度" aria-valuetext={`已审 ${accepted}/${total} 步，${percent}%`}
      value={accepted} max={total || 1}/>
    <p>已审 {accepted}/{total} 步（{percent}%） · 派发 {d.status.dispatchCount}/{d.maxDispatches} 次</p>
    <p>截止 {new Date(d.expiresAt * 1000).toLocaleString("zh-CN", {hour12:false})} · 并发上限 {d.lanes}</p>
    <GoalCosts budget={d.status.budget}/>
    <details>
      <summary>执行边界与验收要求</summary>
      <p>{d.bounds}</p>
      <p>{d.acceptance}</p>
      <p>{d.autoReview ? "自动独审" : "人工独审"} · {d.delegated?"整份委托":"每步"}最多返工 {d.repairLimit} 次 · 自动重排上限 {d.replanLimit} 次 · {d.subscription ? "允许已授权订阅" : "仅免费线路"}</p>
    </details>
  </>
}
