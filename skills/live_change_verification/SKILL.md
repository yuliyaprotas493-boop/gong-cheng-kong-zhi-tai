# Verify a live change

## Check every rebuilt asset

- Treat these checks as your own pre-report checks before you report a deploy as done. Final acceptance verification stays with the user. Upload within the scope the user authorized, ask before a separate destructive step, and do not present these checks as acceptance verification.

- Rebuild the app and then read the built entry file again to list every script and style file it references.

- Push every referenced asset whose file name changed after the rebuild, even when you changed only one kind of file, since a rebuild can rename the other kind too.

- Fetch each referenced asset from the live site and confirm that it loads before you report the deploy as done.

- Name the missing asset and the step that skipped it when a fetch fails, push that asset, and fetch it again.

- Leave saved user records alone while you check the live site, and do not clear or load a save to test a deploy.

## Retest a behaviour change more than once

- Run the changed behaviour in the live interface and read the raw output yourself instead of trusting a summary of it.

- Give the test as an action to do rather than as a question, since a question invites options instead of action.

- Run the same check in at least two fresh runs before you call the change working, since one pass can pass and the next can fail on the same rule.

- Judge each run by concrete effects such as the chosen action being done, the state advancing, and the next options being new, rather than by the text sounding right.

- Report a later failure as the result and keep the change open when a later run fails after an earlier pass, rather than averaging the runs into a pass.

## Land the change on every surface

- Change a hosted page or app only through `artifact.edit` and diagnose it through `artifact.inspect`. Never build or edit its server bundle or other artifact files through `muse.exec`, since a hand built bundle can leave every scheduled action failing while local files look updated.

- Treat an error saying the server bundle was not built by the artifact builder as a broken live entry, not as a minor warning. Rebuild through the artifact tools, then prove the repair at the entry the user actually opens before you report the change as done.

- List the full impact surface before you change a system, roster or feature. Cover the backend and data, the interface, groups and member records, roster and rule files, the repository and its update record, and the exact entry the user opens, then check each item or name it as unchanged.

- Verify the exact entry the user opens after the change. Confirm it loads current real data rather than an empty state, a stale snapshot or sample records, and confirm renamed groups, roles and members appear there rather than only in a backend file.

- Prove a live or realtime display keeps moving, not only that it was backfilled once. Watch the data timestamp advance across an interval at the user entry, show last update time and feed alive or broken state, and mark a value that cannot be read as unknown with the reason instead of showing zero or blank.

- Leave one writer for each live feed. Stop the old collector or delivery job when a direct route replaces it, then watch for the old writer reviving and overwriting fresh data with a stale snapshot.

- When demo, sample or annotation content must be removed, scan every surface including the shared repository and generated files, then have independent review search again. A leftover on any surface means the removal is not complete.

- Look at the rendered page or recording yourself before you report a visual change. Check content height against the viewport, the last line for clipping, abnormal blank space, horizontal overflow, touch targets and the bottom bar, and fix what you see instead of waiting for the user to point it out.

- Put the visible change where the user will see it on the first screen when that is what they asked to judge. A change buried in a deep page does not count as the requested visible improvement, and a before and after view at phone width should mark what changed.

- Follow the standing handling rule for a package the user supplies before you offer merge, preview or archive choices. When that rule or the user's words make the package authoritative and call for direct replacement, back up the old version, replace it whole, remove files that are not in the package, and ask only about a separate destructive step such as force pushing a remote branch.

- Treat synced as a claim about every named surface, not about the one you just edited. Check the live entry, the remote repository, the rule and skill documents, and the roster or data records separately, and name any surface that is still on the old version instead of reporting the whole change as synced.

- Check the underlying object type and action path, not only its label. A seat or person that should open as a direct chat fails verification when it is still a group object with members, and a renamed group, role or page fails when opening it does not reach the new thing.

- Treat a rule written into a document as unlanded until the mechanism is wired in source. Change the code and data path that enforces it, run the real pipeline once, and verify the new fields or behaviour at the entry the user opens and in the shared repository. Text, code, data and display must agree before you report the rule as in effect.

- Turn a machine checkable rule into a gate that runs before the action it guards, such as before a push, a dispatch or a completion report. On a hit, take the automatic repair route first and stop for the user only when the step is irreversible, and verify the gate itself runs in continuous integration or the real pipeline instead of assuming a committed file is active.

## Verify the repository and its gates

- Scan the whole tree before you push to a public repository, including frontend source, generated files, snapshots, data files and documents. Look for secrets, local paths, private project names, personal records and private financial rules, since a scan of backend files alone misses hardcoded and generated leftovers. Report the current tree and the commit history separately, and never claim history is clean when only the current version was cleaned.

- Verify a history cleanup from a fresh clone across all branches and tags, with the removed paths absent from the full log and the current tree complete. Report residual references the host still keeps, such as old pull request refs or caches, and any backup mirror that still holds the removed material, instead of claiming the history is thoroughly gone.

- Run the test suite from a clean clone before you report a repository ready for outside review. Tests must create their own temporary directories and receive explicit paths rather than assuming runtime directories, home directory layout or locally installed skill files that a clone does not have.

- Keep continuous integration able to build what the code fail closes on. Every workflow that runs the tests installs each required toolchain and builds each required binary, the documented runtime version matches the package manifest, and a missing binary fails with a clear exit rather than an uncaught traceback.

- Confirm the pushed head actually ran in continuous integration and read its result. A locally prepared workflow patch, a local test pass or a pushed file is not a green run.

- Check the whole exposed surface, not only the endpoint that already has a guard. Every route serving the same data carries the same token and host check, a health route returns only minimal liveness fields, and token or secret files refuse to follow a symbolic link.

- Treat error masking as a failed check. A broad exception handler must not turn server faults into a client refresh or conflict response, and silent exception swallowing in loops, watchdogs and sync paths needs a structured log or counter so a stall is visible instead of looking alive.

- Make a gate prove it can fail. A checker that swallows its own failure, a merge gate that does not run the checker self test, or a partial green presented as overall green is a false pass, so run a known bad input through the gate and confirm it blocks.

- When two implementations must agree, compare them against one shared explicit table rather than each runtime built in classification. Include edge inputs such as high code point characters in the comparison matrix, since runtime table versions diverge silently.

- Re scan after an automated cleanup edit. A comment or annotation inserted by a scan fix can break syntax or leave the flagged content in place, so compile or parse every edited file and run its tests before reporting the cleanup done.

## Stop a repeatedly failing schedule

- Check `cron.runs` after you create, change or repair a scheduled refresh, and require one successful run plus fresh data at the user entry before you call the schedule working.

- Match every scheduled action argument to its declared type before you schedule it. When an action field declares a string, pass serialized text rather than a raw object, then run the job once and read the result, since an invalid argument type fails identically on every scheduled run.

- Repair the cause or disable the job with `cron.update` after the same deterministic error repeats, instead of letting a short interval job fail for hours. Re-enable it only after the cause is fixed and one run succeeds.

- Treat repeated worker startup timeouts, overload rejections and database admission timeouts as a backoff signal. Lengthen the interval, stagger overlapping refresh, sweep and watchdog jobs and stop piling retries onto an overloaded worker, then report the feed as broken with its last update time until a run succeeds and the timestamp advances.

- Report a disabled or repeatedly failing schedule plainly with the last error, the time data last updated and what will restore it. Do not describe stale data as live and do not hide the failure behind a local build or screenshot.

## Diagnose from the observed sequence

- Walk the exact sequence the user followed page by page before you change anything, and name the page where the observed state first differs from the expected state.

- Change only the part that the differing page points to, and leave the rest of the mechanism alone.

- Repeat the same sequence after the fix and check that each page now shows the expected state.

## Available connectors

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.

## Alternatives for better results

- Stop after the same step fails twice in a row, name the failing step and what you already tried, and ask for a different direction instead of repeating the same check.

- Say plainly that one run is not a pass when the user asked for a single run, and name the runs still missing.

- Keep a short note of the failing asset or rule and the run that exposed it, so the next check starts from that failure instead of from the beginning.
