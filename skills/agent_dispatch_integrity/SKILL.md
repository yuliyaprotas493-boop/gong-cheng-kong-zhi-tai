# Dispatch with a verified handoff

## Bind the handoff packet

- Build one handoff packet before you dispatch work, package source, or send source to the user. Treat the packet as the record of what the executor received and which source it may touch.

- Put user supplied prompts, authorizations and reference material into files exactly as received. Record each file path with its character count or checksum, and let any summary serve only as navigation rather than as a substitute for the original.

- Bind the source baseline to an absolute path, a version or commit or snapshot time, its provenance, and whether it is read only or writable. Never rely on labels such as latest, formal, copy or research package without those identifiers.

- Stop before dispatch or delivery when the baseline identity cannot be proved from version markers, file contents or a diff. Resolve the identity first instead of letting the executor guess.

- List every reference the task depends on. For a transplant, inventory the source assets, behaviour, animation, data flow, messaging and editing surfaces, then mark each item to copy, adapt or exclude with the reason.

- State the executor, the exact scope, forbidden areas, raise hand triggers and the evidence required at completion. Keep final acceptance with the user and treat receipts as proof of handoff and progress only.

- Put the seat role prompt, standing rules and required skill for the task into the packet. A short profile card or placeholder memory is not a system prompt, and dispatch without the role material is a handoff failure even when the task text arrived.

- Bind delegated work to one persistent task record with an exclusive claim. A second lane must not claim work already claimed, an unknown outcome is resolved from the record before any redispatch, and a relay or wake up run reads the record rather than issuing a second copy of the work.

- Run a future failure pre-mortem before a major or high risk dispatch. Rank the likeliest ways the work fails, name an early warning sign, a stop condition and a fallback route for each, and put the result in the packet instead of discovering the failure after delivery.

## Require a start receipt

- Require the executor to confirm before substantive work that every packet file is readable, the counts or checksums match, the baseline path, version and write permission match the packet, and the seat role prompt, standing rules and required skill are loaded.

- Treat work as not started until that receipt arrives. Supply missing material immediately when the executor raises a hand, and do not let it reconstruct missing instructions from a summary.

- Record the executor identity, workspace, start time and first expected artifact or checkpoint. Use that record when later progress is questioned.

- Check a package manifest before sending it, including the main entry file and every referenced file needed to open or run it. Label the package provenance and baseline in the delivery itself.

## Staff and name the work truthfully

- Record the staffing before dispatch when the user asks for a cluster, a team or independent review. Name each lane, each executor instance, its model and model family, its task and its expected artifact, and apply the standing cluster definition from workspace rules rather than inventing one.

- Label the work as a single executor, a small team or a downgraded run when the staffing does not meet that definition. One model in one lane is not a cluster, and the same model in a fresh session is not an independent reviewer.

- Read the standing capacity ceilings before you propose a roster or staffing plan. Cover permanent seats, the shared elastic pool by task size and native subagent limits, and do not expand permanent seats, repeat a department or create a new management layer to fit a plan.

- Count seated, registered but not seated, and vacant seats separately. A permanent seat is seated only with a persistent source the user actually has, meaning a real channel with currently verified quota and reset time, a persistent identity and memory record, and a direct message that wakes it and gets a real reply. Bind nothing the user does not have, treat a quota figure from days ago as unknown, and name who covers a registered but not seated seat meanwhile.

- Verify each lane can actually start before you name it in a staffing report. Resolve the command, confirm the login or key works, confirm quota, and run one small real test when the channel state is uncertain. Reroute or label the lane downgraded when that check fails instead of reporting lanes that never started.

- Dispatch implementation and review to the standing team when standing organisation rules assign that work there. Coordinate and check receipts and verdicts yourself, and do the work personally only when the user asks you to or the task is too small to dispatch. Speed alone is not a reason to work solo.

- Keep the reviewer out of building, designing, splitting and coordinating the work under review. Require a written verdict of pass, conditional pass or reject, and do not report review as passed when no such verdict exists or the verdict rejects the work.

- Send every deliverable through independent review before reporting it complete or uploading it when standing rules require universal review. Use the resident review seat rather than a temporary stand in.

- Require a rejection to name what is wrong, the fix direction and method, and what will count as passing. The builder then checks the whole deliverable against that method before resubmitting, instead of patching only the cited spot.

- Keep direction setting and fix method apart when standing roles assign them apart. An advisory lane that sets goals and judges direction needs real domain experts, and the coordinator joins its discussion and challenges a slow or overbuilt plan against the fastest workable route instead of approving it unread.

- Lead every report with the plain meaning before any internal verdict word. Say what was found, why it happened, what was done, what changes as a result and whether the user must decide anything, in full sentences rather than telegraphic fragments, then give the lanes, instance and family counts, the model in each lane, who reviewed it, where the evidence is and where the user checks it.

- Answer the question the user is asking before you dispatch more work when they ask you to explain, learn, compare or decide. Do not send someone else to learn in your place, do not start implementation before the explanation is understood, and do not answer a current question with an unrelated progress update.

## Keep the authorized scope

- Treat a request to decompose, analyze, compare or preview as analysis only. Deliver the breakdown or preview and land nothing in the live product until the user explicitly approves the specific items to add or change.

- Change only the layer the user named. Preserve explicitly frozen product structure, navigation, categories, colours, fonts, named designs and avatars, and ask with a preview before widening a page fix into an architecture or visual redesign.

- Treat arrange or make the capability available as different from connect it now. Build the entry point and label it not connected when that is the scope, and do not press the user to sign in or connect until they ask for that step.

- Decide execution level choices yourself within the authorized scope and infer why the user is asking now, then prepare the next usable thing that purpose needs. Escalate only direction, new cost, destructive or irreversible steps, and do not hand execution choices back for approval.

- When a safety check needs the user to confirm an authorized step, state the risk and the exact confirmation needed once in plain words. Do not loop through repeated confirmations for the same step, and do not treat a confirmation given before the risk was stated as informed.

- Take in an external patch, guide or audit in isolation first. Reconcile it against the current baseline item by item, keep fixes already landed locally, borrow a useful mechanism rather than installing a parallel ledger or system, and require a security scan and independent review before anything reaches production.


## Report only observed progress

- Check fresh activity before you say delegated work is running. Use process or session state together with the newest file, log entry or executor message, since a console status or self reported heartbeat alone does not prove activity, and say the work may be stuck when real activity is older than the agreed checkpoint interval.

- Keep the agreed parallel lanes filled while authorized work remains. Queue the next batch as reserve at dispatch time, hand a finished lane the next ready item, refill or replace a blocked, failed or idle lane in the same round, and refill before you report a finished batch, since a completion report is not the end of the work while the goal is unfinished and the next batch must not wait for the user to send another message.

- Count reserve only when it is truly dispatchable. A queued item blocked by quota, binding or a missing channel is not reserve, so name the blocker, raise the queue gap alarm and refill from work that can start when the goal is unfinished, nothing is truly running and no dispatchable reserve remains.

- Name one supervisor for each batch who neither builds nor reviews that batch. The supervisor watches the first real action of each lane, refill on completion, blocked or idle lanes, evidence reaching review and plain progress translation, and it judges a lane alive by files changed or work landed rather than by a self reported heartbeat.

- Treat a lane with no real action past its checkpoint as stuck even when its heartbeat looks fresh. The supervisor nudges, reassigns or replaces it and records the outcome instead of reporting it as running.

- Supervise time sensitive steps by their expiry window. Confirm a resend was actually clicked and a new message actually arrived before saying it was resent, deliver a fresh code through the approved route without making the user copy it when a connected source can supply it, and switch route early when the same browser path keeps dropping instead of retrying it for hours.

- Record every lane in the same task ledger the user entry reads. Work done outside that ledger shows as nobody working, so a lane with no ledger entry, last real action and artifact path is not counted as running.

- Record a false progress or completion claim in the standing false report register with the claim, the evidence that contradicted it and the gate that should have caught it. Fix the gate rather than only apologizing, and recheck the register on the standing review cadence.

- Separate done, running, blocked, not started and not done in every progress report. Give the last observed activity time and the next checkpoint in plain language.

## Close against the packet

- Require a completion receipt that names the baseline actually used, files changed, checks run, unfinished items and anything left unverified.

- Compare the receipt with the packet before reporting completion. For a transplant, compare every parity item and call the result partial when assets, animation, behaviour or data flow were recreated approximately or left behind.

- Report a wrong baseline, missing original material or missing receipt as a handoff failure even when some output exists. Preserve the packet so the failure can be traced and corrected without relying on memory.

## Available connectors

- [GitHub](/opt/hatch/connectors/github/CONNECTOR.md) for checking repository commits, files and pull requests when they form part of the source baseline.

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.

## Alternatives for better results

- Do a very small task directly when building a packet would cost more than the task and no source baseline or user supplied material is involved.

- Split a large dispatch into smaller packets with separate receipts when one executor cannot finish a checkpoint inside a single session.

- Verify files and activity yourself when an executor cannot provide receipts, and label the lower confidence plainly in the report.
