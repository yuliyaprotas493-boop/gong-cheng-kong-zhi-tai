# Daily Life Skills

## What this is

- This skill curates everyday prompts from a 300 item Chinese Muse prompt library (jasonbitsmith/muse-skills) that fit this user. Use it when the user asks for help with a daily life task in China, such as email, calendar, parcels, bills, train tickets, WeChat, Alipay, health data or photos.

- Each entry names the task, what to ask for, and the honest limit. Most Chinese apps have no direct Muse connection, so the work runs on screenshots, forwarded emails, or exported files, and payment, verification codes and final submission stay with the user.

- Do not treat a prompt here as a new capability. It only names a task Muse can already do with its connectors and browser. Check the connector before promising a direct connection.

## Email and calendar

- For Gmail, search, read, reply and unsubscribe with the Gmail connector. Ask the user for the sender, subject or date when the request is vague.

- For Google Calendar, read the day and free time with the Google Calendar connector, and move or create events only when the user names the exact change.

- For a shared document, read it with the documents skill and summarize decisions and owners before drafting anything.

## Parcels and shopping

- For a parcel that is stuck, ask the user for the tracking number and check it with the browser, then report the status and the delay in plain words.

- For a Taobao order list, use the order confirmation emails in Gmail to rebuild the list by month and total, and name the order number and date for a single item.

- For a JD price protection check, ask the user to open jd.com in Chrome while logged in, export cookies with Cookie-Editor, and paste the result, then check the price protection page daily.

- For a Douyin product the user found, ask for the video link or screenshot, record the product name and price, compare it with similar items, and wait a night before reminding the user to buy.

- For a Xiaohongshu guide, split the selling points from the comment feedback, flag advertising language, and give a one line verdict on whether it is worth going.

## Bills and money

- For an Alipay bill, ask the user to forward the emailed bill, then classify spending by category, list subscriptions and auto payments separately, and compare with last month.

- For a WeChat bill, ask the user to export the bill from WeChat to email and forward the file, then classify by person and separate money in from money out.

- For a utility bill book, ask the user for each account number and due date, build one table, and remind three days before each due date. Never store a payment password.

## Travel in China

- For a 12306 waitlist ticket, open the 12306 web page in the browser to check the queue position, remind the user when it is close, and leave payment and verification codes to the user.

- For a Ctrip change or refund, ask the user to forward the order confirmation email, work out the change fee from the rules in the email, and wait for the user to confirm before touching the order.

- For a Gaode ride receipt, ask the user to forward the electronic receipt, fill the reimbursement table by date, and flag any amount that does not match.

## WeChat and local apps

- For a WeChat chat record, ask the user to send a long screenshot, extract the agreed price, time and address, and store them so a later question can be answered from the stored record.

- For a Cainiao pickup code, ask the user to forward the pickup SMS or screenshot, arrange the codes by station distance on one screen, and flag any code close to expiring.

- For a Bilibili video, ask for the link, build notes from the subtitles with timestamps, and say plainly when a part has no subtitles and cannot be read.

## Health and photos

- For Apple Health, read sleep, steps and workouts with the Apple Health connector and answer in plain words, naming the date the data covers.

- For a photo search, ask the user to describe the photo, search the media library, and show the matching images without guessing at people or places.

## Available connectors

- [Gmail](/opt/hatch/connectors/gmail/CONNECTOR.md) for searching, reading and replying to email.

- [Google Calendar](/opt/hatch/connectors/google_calendar/CONNECTOR.md) for reading and changing calendar events.

- [Apple Health](/opt/hatch/connectors/apple_healthkit/CONNECTOR.md) for reading iPhone synced health metrics, sleep and workouts.

- [Google Drive](/opt/hatch/connectors/google_drive/CONNECTOR.md) for finding and reading files the user shares.

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find related skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.
