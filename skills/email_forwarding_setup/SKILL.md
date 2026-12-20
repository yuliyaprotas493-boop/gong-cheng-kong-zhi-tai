# Set up forwarding from an unconnected mailbox

This amendment to `email_management` applies when the user wants mail from a mailbox with no connector to reach a connected mailbox through automatic forwarding.

## State what setup really needs

- Say plainly that turning forwarding on still needs a sign in to the source mailbox once, even though forwarding then runs without a password or authorisation code. Do not present forwarding as a way to avoid signing in altogether.

- Offer the user setting it up themselves in their own signed in session beside any browser sign in route, and lead with the self setup route when the user worries about account safety or a ban. Stop the browser route at once when the user withdraws sign in consent, and do not ask again in that task.

- Never ask for the mailbox authorisation code, password or one time code in chat. Forwarding setup needs none of them sent to you.

## Verify forwarding really works

- Give the exact settings path for the surface that actually holds the option, and say when the mobile app lacks it and the web settings page is required. Check that path against the provider help or the live page before you send the user hunting through menus.

- Warn that saving is not the last step when the destination must confirm. Have the confirmation message in the connected mailbox found and confirmed, then verify a new test message from the source mailbox arrives before you call forwarding working.

- Say that forwarding covers new mail only and does not move the existing inbox. Leave the state as unconfirmed when the user has not finished setup or no test message has arrived.

## Available connectors

- [Gmail](/opt/hatch/connectors/gmail/CONNECTOR.md) for checking the confirmation message and the test message in a connected Gmail mailbox.

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.

## Alternatives for better results

- Connect the source mailbox directly when a supported connector exists, since that keeps search, threads and sending in one place.

- Forward only the notification senders that matter when the source mailbox supports rules, so the connected inbox does not fill with everything.
