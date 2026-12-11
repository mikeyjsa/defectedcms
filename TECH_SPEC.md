# Defected Studio management system

## Application and data

Flask renders responsive pages and runs under Gunicorn on Railway. The service
uses a single replica and a persistent volume mounted at `/data`. SQLite
stores accounts, invitations, events, financial entries, messages, to-dos,
reminders, audit activity, and uploaded files. The app refuses to start on
Railway without a bound volume. Git tracks app code and public brand assets.
Production data stays on the volume during normal redeploys.

Use `flask --app app backup-db` from Railway SSH for a consistent SQLite
snapshot. The snapshot includes all uploads. Keep an off-volume copy or enable
Railway volume backups. The saved session key remains on the same persistent
volume unless the host supplies a stable environment secret.

## Workflow

- The dashboard opens first. It shows forecasts, actuals, upcoming events,
  forecast variance, and events that need financial attention. Forecast windows
  are 30, 60, 90 days or all upcoming events. An independent month filter
  controls completed-event actuals. The upcoming list shows the forecast and
  amounts received or paid so far for each event. Missing forecasts display as
  blanks, and the projected profit total includes fully budgeted events only.
  Upcoming booking cards and outstanding alerts are shown first. The chart and
  prior results sit under an expandable financial detail section.
  A responsive chart compares forecast and recorded cash for the same upcoming
  events. Its event selector switches from the period total to an individual
  event, and the chart distinguishes missing projections from amounts of zero.
- The calendar supports month navigation and event creation on a selected date.
  Events hold event type, times, status, organizer, optional client, attendance,
  social links, music style, notes, a private event image, and event documents.
  Calendar status labels and colours distinguish enquiries, pending deposits,
  confirmed events, and other statuses. Opening an event shows the Overview
  first, with logistics, client, attendance, notes, image, predicted and
  actual finances, line items, and attachments. The Overview pairs each
  prediction with its linked actual entries on one row. Multiple linked
  payments are totalled there with their details retained. Unlinked actuals
  remain visible on separate rows. Editing stays in the
  corresponding tabs. Overview links directly to recording income and adding
  an expense, with the relevant form opened. Additional event fields are grouped
  into an expandable section. Organizers include Venue Defected Studio, WET Productions, and We Techno
  Productions PTY. Existing combined organizer values survive updates.
- Income and Expenses each show predicted and actual entries. Actual entries
  can reference a prediction. The Expenses tab shows one row per predicted cost,
  with predicted and paid totals side by side. Separate controls edit the
  estimate and record payment. Payment notes and invoices expand on demand. The form
  accepts common rand formats and gives inline feedback on failed saves. Historical
  split payments and unlinked actual expenses remain visible and editable.
  Income supports EFT, Cash, and Yoco. EFT and Yoco require a reference. Income and
  paid expenses accept common rand formats, and finance errors appear on the tab. Expenses have a category, title,
  description, quantity, unit cost, and total. The server calculates predicted
  totals from quantity and unit cost and rounds to cents. The actual form shows
  the linked prediction and accepts the real total independently. Actual
  expenses can record Cash or EFT and payment notes. Overview and the event
  PDF include both fields. Existing
  lump-sum entries still work. Admins and Managers can add, rename, delete, or restore expense categories
  in settings. Renames update predicted, actual, and general expenses. Deleted
  categories stay on existing records and in reporting filters without
  appearing on new expense forms.
  Quotes, receipts, invoices, and proof of payment can accompany either entry.
  Completed events can be financially closed or reopened. Cloning copies event
  details and optionally predictions, with fresh transaction and attachment state.
- Event Details supports append-only discussion notes, stamped with the author
  and Cape Town date and time. Notes also appear on Overview. Cloning skips
  discussion history and manually assigned shifts.
- Admins and Managers assign, edit, or remove staff shifts from Event Details.
  Shifts have a staff member, start and end, and optional staff instructions.
  A predicted staff expense automatically schedules the staff member for the
  event's start and end. Event time changes update the automatic shift.
  Multiple predictions for one person produce one shift per event. A manual
  shift overrides the automatic hours. Copied staffing predictions on a
  cloned event calculate shifts from the new event dates.
  Staff sign in at `/staff-login` with a privately issued four-letter code and
  only see their own assigned shifts that have not ended. Cancelled and
  completed events are excluded. Staff sign-in replaces the current browser
  session, expires after 12 hours, and cannot access management pages. Codes
  are generated randomly, stored as a keyed digest, and can be replaced or
  revoked. Sign-in attempts are limited. Staff only see event names, shift
  times and shift instructions, not management notes or finances.
- Staff stores each person's name, position, and default hourly or once-off rate.
  Owners and Managers can maintain the directory. Selecting staff in a predicted
  event expense fills the current rate. Hourly expenses multiply by hours and
  once-off expenses default to a quantity of one. The prediction can override the
  rate, and the final payment starts with the estimate as an editable suggestion.
  Staff identity and rate type are saved with the event expense, so directory
  changes and archiving do not rewrite existing event costs.
- General Expenses records venue overhead such as maintenance and setup
  outside individual events. It stores payment date, amount, category, payment
  method, supplier, notes, and an optional invoice or receipt. Managers and
  owners can add or edit records. Viewers can read and export them. The dashboard
  shows a venue-wide monthly total separately from event financials. The tab
  supports date, category, and method filters with CSV and branded PDF exports.
- Reports support filters, CSV export, and branded landscape PDFs. The PDF
  carries the studio logo, report filters, totals, paginated details, and date.
  Each event also offers its own PDF with event metadata, financial totals,
  individual income and expense entries, and supporting file names. File
  contents stay accessible through the authenticated app.
- Documents is a shared venue library for licences, reference documents, and
  images. All signed-in users can view or download files. Owners and Managers
  can upload PDF, JPEG, PNG, GIF, or WebP files up to 10 MB each.
- The fixed bottom-right messenger bubble opens the Studio inbox in a modal
  above the current page. Conversations are grouped by teammate with sent and
  received history, Cape Town timestamps, unread counts, and periodic refresh
  while open. Older records that only stored a date display that date. Team members
  can send direct messages, assign a to-do or dated reminder, mark their own
  items read or complete, and see outstanding event alerts. Reminders and alerts
  are in-app. Event alerts cover missing forecasts, projected loss, and overdue
  financial review. The bubble shows open inbox items and event alerts.

## Access and interface

Admins can view the account list, invite users (including other Admins),
edit login email, role, and access, and revoke pending invitations from Team
Settings. The original owner and the acting Admin cannot be disabled or
demoted through that screen. Managers have the same operational access and
expense category settings, while user administration routes are Admin-only.
Viewers have read access and can use the inbox. Team messaging retains a
recipient picker separate from account administration. Files, documents,
reports, and messages require sign-in, and messages are visible only to sender
and recipient. Passwords are hashed. Forms use CSRF tokens, sign-in attempts
are rate limited, and Railway uses HTTPS-only session cookies.

The interface uses Defected Studio's logo, charcoal, off-white, and orange.
Tablet and phone layouts use compact navigation, touch-sized primary controls,
scrolling data tables and calendar grids, and a fixed messenger button.
