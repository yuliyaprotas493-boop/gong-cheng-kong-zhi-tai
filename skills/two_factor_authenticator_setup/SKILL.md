# Set up authenticator two factor authentication

## Choose a path the phone can actually complete

- Ask where the QR code will be displayed and where the authenticator app lives before you give scan instructions. A phone camera cannot scan a code shown on that same phone, and a screenshot saved to the photo library is not a scan path for authenticator apps that only scan live.

- Offer manual setup key entry as the main path when the code and the authenticator are on the same phone. Prefer opening the account security page in the user's own phone browser, so the user copies the setup key into their own clipboard and pastes it into the authenticator without the key entering chat.

- Explain that restarting setup in a different browser can generate a different setup key. Tell the user to finish in the browser that showed the key they copied, and to abandon the earlier setup page instead of mixing codes between the two.

- Keep the setup key, one time codes and recovery codes out of chat. Treat the setup key as a long lived secret that can generate every future code, not as a one time code, and decline to read, copy or relay it even when the user asks you to send it.

## Walk the setup in order

- Confirm the current two factor status and deadline on the account security page before you start, and stop if it is already enabled instead of enrolling again.

- Complete any confirm access step through the route the user chooses, such as an emailed code handled through the protected code flow or an approval in the provider app already signed in on their phone. Do not switch routes midway once a code has been sent unless that route fails.

- Guide manual entry step by step. Name the account label to use, paste the setup key with no extra spaces, keep the time based type, then return to the same setup page and enter the current six digit code before it rotates.

- Pause before the final enable step until the user confirms the recovery codes are saved somewhere they control, such as on paper or in their password manager. Do not ask to see them.

- Verify the security page shows two factor authentication enabled after the final step, and report that state with what the user will need at the next sign in. Leave the setup labelled unfinished when any step is still waiting on the user.

## Available connectors

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.

## Alternatives for better results

- Use a second screen for the QR code when one is available, since scanning avoids manual key entry and the copy and paste errors that come with it.

- Use the provider app approval route for confirm access when the user already has that app signed in, since it avoids waiting for an emailed code.
