# Route model work by funding source

## Classify the funding source before dispatch

- Classify every model route before you dispatch work or start an experiment. Use one of these classes: subscription or free quota already paid for, metered relay or API balance, or a public preset key shipped with a site or app.

- Read the current standing caps and alert thresholds from memory and workspace rules before you choose a route. Do not invent a cap, and do not treat a remembered cap as current when a newer rule supersedes it.

- Read the standing list of banned accounts and routes before any quota probe, comparison or dispatch. Do not probe, compare or recommend a banned account even for a read only quota check, and report only the routes the user still allows.

- Classify each channel by how it is repaired as well as how it is funded. Mark an API key shell that works once a key is filled in separately from an account subscription that depends on a signed in account, and record the true test status, quota and reset time or unknown, and the exact repair entry for each channel. Keep that record the same in the local console and in any shared repository, so the user can see whether the fix is filling a key or signing in.

- Reuse the existing generic quota pipeline before you build a new one. Let registered providers follow that pipeline automatically, mark unregistered providers as awaiting registration, and invent no quota figure for a provider the pipeline cannot read.

- Prefer a subscription or free route that can do the work well and finish its checkpoint in time before you spend metered balance. Keep metered routes as the fallback unless the user has directed otherwise for that task.

- Never run experiments, batch tests or trial playthroughs on a public preset key. Treat a public preset key as production traffic for real users only, since anyone who can load the page can also spend it.

- Treat checking quota as different from using a route. When standing rules require the user subscribed or free models in each batch, dispatch real coding or review lanes to them and keep model, usage, artifact and test evidence for each lane, instead of doing the large work on native subagents while the subscriptions sit idle.

- Mark a required route degraded by name when its quota is exhausted or its channel fails a real test. Do not silently substitute another model and report the batch as meeting the requirement.

- Name the exact channel whose quota a model name draws on before you dispatch. The same model family can run on a subscription channel, a free pool or another provider shell, and a zero cost figure in a subscription log means included in the subscription rather than unlimited.


## Estimate the burn before you start

- Estimate the worst case burn before a batch or experiment starts. Multiply the planned calls or cells by the expected tokens per call and the route price, and include retries.

- Include the thinking tier and context growth in that estimate. Apply the standing thinking tier ceiling, split an unbounded long task into bounded pieces, since a higher tier or a growing context can burn far more per step than the first step suggests.

- Default to a low thinking dispatch shape for providers whose reasoning burns quota fast. Use a short prompt, a small slice, only a few questions, conclusion first with a word cap and direct output, and stagger lanes serially instead of multiplying high thinking by many parallel open ended reviews.

- Count a truncated or empty reply as burn with no result. Do not retry the same prompt shape that produced it, and shrink the slice or change route before spending again.

- Recheck quota at checkpoints inside a batch, not only before it. A pool that looked ample at dispatch can be exhausted within the hour when many lanes run at once, so stop at the standing threshold and report the change instead of quoting the earlier figure.

- Stop and report before the remaining quota crosses the standing stop threshold. Name the route, the tier, the work that burned it and the replacement route instead of running into the limit.

- Stop and reroute when the estimate cannot be made, when the route price is unknown, or when the estimate would cross a standing cap. Shrink the batch or shard it into a small first run instead of starting the full run blind.

- Check the balance or remaining quota on the chosen metered route before the run when the provider exposes it. Record the starting figure with the dispatch record.

- Verify a newly claimed route with one small real task before you count it as usable quota. Report a route that fails that check as unavailable instead of leaving its quota silently unused.

## Keep a bound seat supplied

- Check remaining quota and reset time in the current round before you bind a channel to a permanent seat or name it as the replacement. Do not bind a channel with no quota or unknown quota, and do not pre-bind an unverified backup.

- Refresh quota on the standing schedule and push the result down to seat level. Replace the seat channel only when a real test confirms quota is insufficient or exhausted, choose the next candidate verified usable in that same round, update the seat record and display, and report which seat changed and why. Leave the seat alone when the figure merely cannot be read, and mark that state plainly.

## Route by time as well as cost

- Estimate latency and set a checkpoint before you assign work to a free or subscription route. Prefer that route only when it can plausibly finish the checkpoint in time, since efficiency outranks saving quota when the user has set that priority.

- Keep a slow free route off the critical path. Move the work to a stronger subscription route as soon as a checkpoint is missed or activity stops, instead of waiting for the user to ask why nothing has finished.

- Give each verified free pool route chores and small slices that share subscription load. Mark routes that time out or hit limits as excluded rather than counting them as capacity.

- Watch the quota of a named relay executor while it works. Report before it runs out and name the replacement route, rather than discovering the exhaustion from a stalled task.

## Watch the burn while work runs

- Check the balance or usage again after the run and record the actual burn beside the estimate. Investigate any large gap between the two before the next batch.

- Report immediately when daily metered burn crosses the standing alert threshold, and name which route and which work caused it. Do not wait for the user to notice a missing balance.

- Rotate or limit a public preset key as soon as misuse or experiment traffic is found on it. Confirm the replacement key carries a hard cap and the cheapest suitable default model, and that the old key no longer works.

- Keep credentials out of chat, memory, skills and task files. Record only the route class, cap, balance figures and burn, never the key itself.

## Available connectors

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.

## Alternatives for better results

- Run one representative cell first and measure its real latency and burn before committing to a full matrix.

- Split a large experiment across routes with spare subscription quota instead of concentrating it on one metered balance.
