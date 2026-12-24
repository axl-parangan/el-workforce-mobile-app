# Mobile QA checklist

Manual checks on an Android emulator (and later a real Android phone and an
iPhone), run against the development backend. Automated tests cover the
logic; this list covers what only a device can show: layout, safe areas, the
keyboard, GPS, connectivity changes and app lifecycle.

## 0. Set up and launch (Android emulator)

### Prerequisites

- Docker, for the backend and database.
- Node.js (CI uses Node 22) with npm.
- The Android SDK, with `emulator` and `adb` on your `PATH`, and an Android
  Virtual Device (AVD). On the development machine:
  `emulator -list-avds` lists `Pixel_8` and `Medium_Phone_API_37.0`.
- Expo Go is installed on the emulator automatically by `npx expo start`
  (press `a`). All native modules the app uses are included in Expo Go.

### 0.1 Start the backend and database

From the repository root:

```bash
# First time only
make env               # creates .env from .env.example; then set DJANGO_SECRET_KEY and POSTGRES_PASSWORD
make build

# Every time
make up                # db + backend on http://localhost:8000
make migrate           # applies new migrations (e.g. timekeeping 0004)
curl http://localhost:8000/api/v1/health/    # {"status":"ok","database":"ok"}
make logs              # optional: follow the server log (Ctrl+C to stop)
```

If `make up` fails with "failed to add the host … pair interfaces:
operation not supported", the `veth` kernel module is not loaded; run
`sudo modprobe veth` (or reboot) and try again.

### 0.2 Point the app at the backend

The Android emulator reaches your computer as `10.0.2.2`:

```bash
cd mobile
cp .env.example .env.local     # first time only
# mobile/.env.local must contain:
# EXPO_PUBLIC_API_URL=http://10.0.2.2:8000/api/v1
```

`EXPO_PUBLIC_*` values are built into the bundle: after changing
`.env.local`, restart Expo with `npx expo start --clear`.

### 0.3 Start the emulator

```bash
emulator -list-avds            # Pixel_8, Medium_Phone_API_37.0
emulator -avd Pixel_8 &        # boots the emulator in its own window
adb devices                    # wait until it lists: emulator-5554   device
```

### 0.4 Start Expo and open the app

```bash
cd mobile
npm ci                         # first time, or after package.json changes (= make mobile-install)
npx expo start                 # = make mobile-start (from the repository root)
# In the Expo terminal: press  a  to open the app in Expo Go on the emulator.
#   r  reloads the app, m opens the developer menu.
```

`npm run android` (`expo start --android`) starts Expo and opens the
emulator in one step.

### 0.5 Accounts (development database only)

| Role | Email | Password |
| --- | --- | --- |
| Employee | `demo.worker@example.com` | `Demo-worker-2026` |
| LeadHand | `demo.lead@example.com` | `Demo-lead-2026` |
| Manager | `demo.manager@example.com` | `Demo-manager-2026` |
| Admin (superuser) | `demo.admin@example.com` | `Demo-admin-2026` |

These exist only in the development database (there is no seed command).
The LeadHand leads `DEMO-1` and the worker is assigned to it. To switch role,
open **My Account → Sign out** and sign in with another account.

Before starting, check the worker's Time Log: on the development data the
worker may still have an old open session (clocked in since 2026-11-13).
Clock it out with **Clock out of this job only** if you need a clean start;
this closes a long session in the development data.

### 0.6 Emulator tools used below

- **Airplane mode / network off:** swipe down for Quick Settings, or the
  emulator's **⋯ → Extended controls → Cellular**, and turn Wi-Fi off.
- **GPS position:** **⋯ → Extended controls → Location**, set a point and
  press *Set location*. A point far from the job site is flagged for review,
  never refused.
- **Small screen and large text** (reset afterwards):

  ```bash
  adb shell wm size 720x1280          # reset: adb shell wm size reset
  adb shell wm density 320            # reset: adb shell wm density reset
  adb shell settings put system font_scale 1.3   # reset: ... font_scale 1.0
  ```

- **Verifying on the server:** the Manager's Attendance screen, or the
  Django admin at <http://localhost:8000/admin/> (signed in as the Admin).

## 1. Visual QA, role by role

Check on `Pixel_8`, then again with the small screen and 1.3 font scale
from 0.6. Note screenshots of anything clipped, overlapping or hard to read.

### Everyone (do once, as any role)

- [ ] **Sign-in:** blue EL WORKFORCE header under the status bar; the form
  card overlaps the header. Tap Password: the field and **Sign in** stay
  visible above the keyboard (also on the small screen).
- [ ] Wrong password shows "Email or password is incorrect."; an email with
  a trailing space still signs in.
- [ ] **Status bar:** clock and battery icons are white and readable on the
  blue headers. On the dashboard, scroll down: note whether they stay
  readable once the blue header scrolls away.
- [ ] **Section headers:** back arrow, title and subtitle aligned; the arrow
  is vertically centred with the title; long titles end with "…".
- [ ] **Back:** the header arrow, the Android back gesture and the back
  button all return to the previous screen, and from a section to the
  dashboard.
- [ ] **Bottom edge:** with gesture and with three-button navigation
  (Settings → System → Navigation mode), the last item of a long list and the
  dashboard footer are not hidden behind the navigation bar.
- [ ] **Icons:** dashboard tiles show a clock, $, document, bar chart, two
  people, briefcase, checklist and person; nothing misaligned or cut off.
- [ ] **My Account:** profile row (initials, name, email, role badge), sync
  status, **Sign out**.

### Employee (`demo.worker`)

- [ ] Dashboard shows exactly: Time Log, Jobs, My Account. No Payroll,
  Team, Attendance, Reports or Invoicing.
- [ ] **Time Log:** "Today" card; Your jobs; Recent entries with hours;
  This week total. When clocked in: "Clocked in", the job, "Since HH:MM ·
  H:MM:SS" counting every second, **Finish workday** (red) and **Clock out of
  this job only**.
- [ ] Leave Time Log and come back; background the app for a minute: the
  timer continues from the real clock-in time (it never restarts at 0).
- [ ] **History** opens from Time Log → *See all history*; its tabs *My
  sessions* and *On this phone* render.
- [ ] **Jobs:** "Assigned to you" and, after creating one, "Created by you";
  **New job** shows only number, name, address and dates.

### LeadHand (`demo.lead`)

- [ ] Dashboard: Time Log, Jobs, Team, Attendance, My Account. No Payroll,
  Reports or Invoicing.
- [ ] **Jobs:** tabs All jobs / Assigned / I lead / History fit on one line
  (check the small screen); rows show *You lead*, *Assigned* or *Not
  assigned* badges and a chevron.
- [ ] A job the LeadHand does not lead shows **Assign myself to this job**
  and nothing else to manage.
- [ ] **Team:** one card per job the LeadHand leads (`DEMO-1`), crew rows
  with initials and green/grey dots, *Crew and group clock · X of N here*.
- [ ] **Crew** screen (from Team or the job): checkbox rows, **Clock in
  selected**, **Clock out of this job**, **Finish workday**; the lunch panel
  rows (name, Paid, Unpaid) fit with a long name.
- [ ] **Attendance:** tabs Flagged / Pending / All / Refused fit on one line;
  a session opens with its details.

### Manager (`demo.manager`)

- [ ] Dashboard: Time Log, Jobs, Payroll, Invoicing (Coming soon),
  Reports, Team, Clients, Attendance, My Account. Scroll to the footer.
- [ ] **Team:** "On site now X of Y", search, directory rows with initials,
  role or "No app account", and dots. A very long name wraps cleanly.
- [ ] **Reports:** four tiles (Clocked in now, Active jobs, Needs review,
  Refused punches) with real counts; Hours per week and Highlights show
  "Coming soon".
- [ ] **Invoicing:** "Coming soon", "No invoices", outstanding balance "—";
  no buttons.
- [ ] **Jobs → New job:** every field; status picker (5 options) readable on
  the small screen; with the keyboard open, the lower fields (latitude,
  longitude, radius) can be scrolled into view and **Create job** reached.
- [ ] **Assignments:** list card rows; expanding an assignment shows its
  date fields and actions without overflowing.

### Admin (`demo.admin`)

- [ ] Same dashboard and screens as the Manager, with "Admin" in the
  dashboard footer and the My Account badge.
- [ ] **Change LeadHand** is available on a job.

## 2. Employee attendance (online)

- [ ] Clock in to `DEMO-1`: the location prompt appears once; the notice
  says "Clocked in to DEMO-1 … at HH:MM" (company time).
- [ ] Deny location permission, clock in: it is still recorded (flagged for
  review on the server).
- [ ] **Clock out of this job only:** no lunch question; History shows one
  closed session with the right times.
- [ ] Clock in again the same day: a second session appears (multiple
  sessions per day).

## 3. Finishing the workday and lunch

- [ ] Clocked in, press **Finish workday**: "Was your lunch paid or
  unpaid?" with Cancel / Unpaid lunch / Paid lunch, nothing preselected.
- [ ] Cancel: nothing is recorded; still clocked in.
- [ ] Choose a lunch: the notice says "… and finished your workday (paid
  lunch)"; the Today card shows "Workday finished · Finished at HH:MM · Paid
  lunch" and no clock-in buttons.
- [ ] Switching jobs (**Switch here**) never asks about lunch.
- [ ] Offline: Finish workday, then go online; the finish syncs once and the
  card shows the finished day without "not sent yet".

## 4. Offline attendance and sync

- [ ] Airplane mode on. Clock in. The notice says "Saved on this phone"; Time
  Log shows "Clocked in · not sent yet"; a yellow banner shows "1 punch saved
  on this phone will be sent automatically…" (also on the dashboard).
- [ ] Still offline, **Clock out of this job only**. Banner shows 2 punches.
- [ ] Airplane mode off. Within a few seconds (or after foregrounding the
  app) the banner disappears. History, My sessions shows **one** closed
  session with the offline times; History, On this phone shows both as
  "Sent and accepted".
- [ ] Repeat, but kill the app while offline after punching; reopen online.
  The punches sync once.
- [ ] Toggle airplane mode on and off quickly several times while punches
  are waiting. Still exactly one session (no duplicates).
- [ ] Kill and reopen the app while offline: still signed in; Time Log shows
  the cached jobs and status.

## 5. Job switching

Needs a second job: as the Manager, create one and assign the worker to it.

- [ ] Clocked in at job A, press **Switch here** on job B, confirm. Notice
  says "Moved from A to B at HH:MM". Staff attendance shows A closed and B
  opened at the same minute.
- [ ] Offline: switch A → B, go online. Both punches sync, same result.
- [ ] As the Manager, put job B on hold. As the worker (online), switch
  A → B. The notice shows that the clock-in at B was refused and offers
  **Clock back in to A**. Nothing changes until it is pressed.

## 6. Shared phone (account ownership)

- [ ] Signed in as the worker, airplane mode on, clock in.
- [ ] My Account → Sign out: a warning says 1 punch has not been sent and
  stays on this phone. Choose **Sign out**.
- [ ] The sign-in screen says 1 punch is waiting for the account that
  recorded it.
- [ ] Airplane mode off. Sign in as the LeadHand. A blue banner says 1 punch
  from another account is waiting. On the server, the worker has **no** new
  punch.
- [ ] Sign out (no warning). Sign in as the worker: the punch syncs; the
  banner disappears.

## 7. LeadHand crew and jobs

- [ ] As the LeadHand, open `DEMO-1`: Crew and group clock, Crew
  assignments, Attendance for this job, Edit job. No **Change LeadHand**.
- [ ] Crew: select the worker, **Clock in selected**. Results list shows the
  worker accepted.
- [ ] Offline: select, **Clock out of this job**. Message says it was saved;
  after going online, History, On this phone shows the group punch as sent.
- [ ] **Finish workday** for two people with different lunches (use *All
  paid*, then change one to Unpaid): each result shows its own lunch.
- [ ] Join another job (**Assign myself to this job**, online only): it then
  shows as *Assigned*, with no crew or edit buttons. Offline, the button is
  disabled with "Joining a job needs an internet connection."
- [ ] Edit job: only name, address and dates are shown.
- [ ] New job: the LeadHand is shown as leading it.

## 8. Manager and Admin

- [ ] Jobs: search by number and name; status filter works.
- [ ] New job: fill in every field; **Use my current location** fills the
  coordinates; save opens the job with the site location shown.
- [ ] Edit: change only the name; the save succeeds.
- [ ] Assignments → Assign employees: search, select two, assign. One result
  line per employee; an already-assigned employee is greyed out.
- [ ] Change an assignment's dates, end one, cancel one (made in error). A
  cancel on an assignment with attendance shows "end it instead".
- [ ] Change LeadHand: only LeadHand accounts are listed. Designate, then
  remove.
- [ ] Crew group clock while online works, with an optional reason. Offline:
  "need a connection" and **Try again**; after going online, **Try again**
  records it once.
- [ ] Attendance: Needs review lists flagged sessions; approve one with a
  reason. The Manager's own session shows "You cannot review your own
  timesheet."

## 9. Stale data and edge cases

- [ ] Leave the phone offline for over 24 hours (or set its clock forward
  two days while offline): Time Log and Jobs show "may be out of date", and
  clock-in still works.
- [ ] Assign the worker with a future start date: clock-in asks "Clock in
  anyway?" with the reason; Cancel records nothing.
- [ ] A user without an employee record sees "No employee record is linked".
- [ ] Large text (font scale 1.3): Time Log, Crew and Jobs remain usable;
  buttons and badges are not clipped.

## 10. Payroll (Manager and Admin)

Use `demo.manager` (and repeat the key steps as `demo.admin`). Work on a copy
of real data or the demo data; payroll actions are online only.

- [ ] **No money for Managers:** log in as `demo.manager` and open Periods, a preview, a draft,
  an approved and a paid run: no currency symbol, rate, gross, adjustment or amount anywhere
  (no dashes or zeros in their place; the layout closes up), while every hour figure, warning,
  Held back item and action still shows. Share the Summary and Detail CSVs: no rate or money
  columns. Log in as `demo.admin`: the money is all there.
- [ ] **Visibility:** Payroll appears on the Manager and Admin dashboards
  only. Signed in as `demo.worker` or `demo.lead`, there is no Payroll entry,
  and a deep link to `/<role>/payroll` does not open a payroll screen.
- [ ] **Periods:** the current period is marked "Current period"; earlier
  ones "Ended", later ones "Upcoming". Each shows its run status (Draft,
  Approved, Paid, Cancelled) or "No run". **Earlier periods** / **Later
  periods** move the window. Periods run Sunday to Saturday, two weeks.
- [ ] **Before the payroll start date:** periods that end before
  `PAYROLL_START_DATE` (default 2026-12-06) show "Paid before payroll started
  in this app" and "Not used", with no chevron; tapping does nothing, so
  there is no preview or Create. A run that already exists for such a period
  still opens.
- [ ] **Preview** (tap an ended period without a run): the banner says
  nothing is stored. Totals card (payable hours, final pay, worked, lunch
  deducted, travel, gross, adjustments). Employees expand to **By job**
  (job number · client) and **By day** (worked, lunch, travel → hours ·
  amount, "Earlier period" and warning badges). Warnings and **Held back**
  (reason labels, e.g. "Incomplete day · A session is still open") render.
- [ ] **Create draft:** the confirmation shows the period and totals; Cancel
  does nothing; Create opens the run. Creating a second draft for the same
  period shows "A payroll run already exists…" and **Open the existing run**.
- [ ] **Draft run:** status badge "Draft", "can be approved from <date>",
  actions **Approve**, **Regenerate**, **Cancel draft**; each confirmation
  shows the totals. History lists "Created by …".
- [ ] **Approve before the period ends** (create a draft for the current
  period): "This period can be approved from <Sunday 00:00>."
- [ ] **Stale draft:** after creating a draft, reject one of its sessions in
  Attendance (allowed: the run is a draft), then **Approve**: "Attendance
  changed since this draft was made. Regenerate it and check again." with a
  **Regenerate** button; after regenerating, Approve works.
- [ ] **Approved run:** actions **Mark paid** and **Reopen**; no Held back
  section. In Attendance, a session of this run shows the review form with
  **Approve**/**Reject** disabled and "This session is in an approved
  payroll run…".
- [ ] **Reopen:** the Reopen button stays disabled until a reason is typed;
  the confirmation shows the totals and reason; the run returns to Draft and
  History shows "Reopened by … · Reason: …". The session can be reviewed
  again.
- [ ] **Mark paid:** no actions remain; History shows "Marked paid".
- [ ] **Cancel draft:** the run shows "This run was cancelled and pays
  nothing."; its period shows the run as cancelled; a new draft can be
  created for it.
- [ ] **By employee / By job:** the run and preview screens show a toggle.
  **By job** lists Client headings (jobs without a client under "No client"),
  each job with its hours and pay; a job opens to its employees, then days.
  Totals match the By employee view.
- [ ] **Day sessions:** tap a day (either view): each session shows start to
  finish in Toronto time, the job, travel and lunch, a **Corrected** badge
  for corrected sessions, and **Open session** goes to the attendance session
  screen.
- [ ] **TIME LOG export:** **Export TIME LOG (CSV)** shares
  `payroll_<start>_<end>_timelog_<status>.csv`. Columns: Date, Day, Month,
  Year, Client, Manager, Job#, Employee, Start, Finish, Travel, Work Hours,
  Total Hours, Notes, Lunch Deducted, Corrected, Session ID. Compare a few rows
  with the paper TIME LOG; Manager and Notes are empty. The header is row 1,
  even for a draft (no DRAFT row; the file name says DRAFT).
- [ ] **Export (file sharing):** this needs a **new development build**
  (`expo-file-system` and `expo-sharing` were added; rebuild with
  `npx expo run:android` or EAS before testing). **Export summary (CSV)** and
  **Export detail (CSV)** open the share sheet with a real `.csv`
  attachment named `payroll_<start>_<end>_<kind>_<status>.csv` (draft runs end
  `_DRAFT.csv`). Share it to email or Drive, open it in a spreadsheet: accents
  display correctly (the file starts with a byte-order mark), drafts start
  with "DRAFT: these figures are not final…", totals match the screen.
- [ ] **Export fallback:** on a device or build where sharing is not
  available, the export shares the CSV as text instead (same title).
- [ ] **Offline:** turn on airplane mode on a run: "Payroll actions need an
  internet connection." and every action and export button is disabled;
  nothing is queued (History → On this phone shows no payroll items).
- [ ] **Large text** (font scale 1.3): the run screen's totals, employee
  rows and buttons stay readable and reachable.

## 11. Corrections (employee, Manager and Admin)

Corrections are online only and never queued. This section needs the
development build from section 10. Use `demo.worker` for requests and
`demo.manager` for decisions.

- [ ] **Employee request:** History → a closed session → **Request
  correction**. Kinds offered: Clock-out time and Clock-in time (an open
  session offers Close the open session and Clock-in time). The original time
  shows next to the input; the date is fixed for a clock-in, and the work
  date or next day for a clock-out. Enter hour and minute (Toronto time); the
  preview shows what will be recorded. A reason under 10 characters shows the
  live count and is refused. **Send request**: the session shows "Waiting for
  a decision", the day is not paid until decided.
- [ ] **Withdraw:** **Withdraw request** asks for confirmation; Cancel does
  nothing; Withdraw shows "Withdrawn".
- [ ] **Manager decision:** Attendance → **Corrections (N waiting)**. Pending
  requests come first, showing the employee, original → requested time, kind
  and "N days after". Open one: reason, travel, and any "Clock-outs that
  arrived later". **Reject** without a note is refused; with a note it
  rejects and the employee sees the note. **Approve** (note optional) shows
  the session as "Corrected" with the original time ("was …").
- [ ] **Needs review:** a pending correction appears under Attendance →
  **Needs review**.
- [ ] **Stuck session closed:** as the employee, clock in, then (development
  database) leave it open past the work date, or use an old open session. The
  Time screen shows "Forgot to clock out?". **Request correction** →
  Close the open session, a time, a reason and the travel question (nothing
  preselected; refused until answered). As the Manager, approve it. The
  employee can then clock in again, and the day's travel is paid after
  approval only.
- [ ] **Overnight clock-out:** correct a clock-out to the **next day** (e.g.
  work date 24th, next day 02:30). It records as the 25th 02:30 in Toronto
  time and the session shows the longer duration. A time on a daylight-saving
  change (02:30 on the spring date) is refused with an explanation.
- [ ] **Wrong travel at clock-out:** on a finished session choose **Clock-out
  time**: the form opens on the current clock-out and shows the current travel
  ("Currently: 15 min"). Choose a new travel answer and send with the time
  unchanged: it is accepted as a travel-only correction; with neither the time
  nor the travel changed, it is refused with "Nothing has changed". After the
  Manager approves, the session shows the new travel and a draft payroll run
  that was made earlier is stale until regenerated.
- [ ] **Direct correction:** as the Manager, open another person's session →
  **Correct this session**; a confirmation says it takes effect now. The
  button is absent on your own sessions and disabled for a session in an
  approved or paid payroll run.
- [ ] **Offline:** with airplane mode on, Request correction, Withdraw,
  Approve, Reject and Correct this session are all disabled with "Corrections
  need an internet connection."; nothing is queued.

## 12. Lunch corrections (employee, Manager and Admin)

Online only. Needs a day finished with a lunch choice (unpaid, say) and one "Clock out of
this job only" day. Use `demo.worker` and `demo.manager`.

- [ ] **Lunch card:** History → a session: "Lunch for this day" shows the day's lunch
  (for example "Unpaid lunch"). On a day that was never finished it says "No lunch
  recorded (the day was not finished)".
- [ ] **Employee request:** **Change lunch** → the form shows the current choice and
  asks Paid or Unpaid, with nothing preselected. Sending without a choice, with the
  lunch the day already has, or with a reason under 10 characters is refused on the
  phone. A valid request: the session shows "Waiting for a decision" ("Lunch: Unpaid →
  Paid"), the card says a lunch change is waiting, and **Change lunch** is gone.
- [ ] **Withdraw:** on the carrying session (the day's last or finishing one),
  **Withdraw request** asks for confirmation; after it, **Change lunch** is back.
- [ ] **Blocked by a time correction:** with a clock-out correction waiting on that
  session, **Change lunch** answers "A time correction for this day is waiting for a
  decision. Change the lunch after it is decided."
- [ ] **Manager decision:** Attendance → **Corrections** shows "Lunch: Unpaid → Paid"
  with "N days after"; the detail shows current and requested lunch and the reason.
  **Reject** needs a note; **Approve** (note optional) then shows the session's
  **Lunch corrected** badge ("was Unpaid") and no "Corrected" badge unless its times
  were also corrected (then both show).
- [ ] **Pay follows:** a payroll **draft** made before the approval is stale ("Attendance
  changed since this draft was made"); after **Regenerate** the day's lunch deduction
  has moved by 30 minutes, and the TIME LOG's "Lunch Deducted" shows it.
- [ ] **Never finished day:** adding **Unpaid** to a "clock out of this job only" day
  deducts 30 minutes from the latest session (and the day can still be clocked into
  again).
- [ ] **Locked run:** for a day in an **approved** payroll run the Manager's direct
  change is disabled ("…can no longer be reviewed or corrected"), and an employee
  request is refused with the same plain message.
- [ ] **Direct change:** staff session screen → **Change lunch for this day**: a
  confirmation says it applies at once. It is absent on your own sessions.
- [ ] **Offline:** with airplane mode on, **Change lunch**, the form's send button,
  Approve, Reject and the direct change are all disabled with "Corrections need an
  internet connection."; nothing is queued.

## 13. Client Manager (clock-in, corrections, invoicing)

Needs a client with **Uses Client Managers** on and at least two active Client Managers
(say Brad George and Will Moodie), a job under it with the demo worker and demo lead
assigned, and a second job whose client does **not** use Client Managers. The dev
database needs `migrate` first (`timekeeping 0008` and `0009`). Open the job list once
online so the phone caches the names.

- [ ] **Online, individual:** the worker taps **Clock in** on the Client Manager job.
  "Which Client Manager is this for?" lists both names and **Not sure**, with nothing
  selected, and the clock-in is not sent until one is chosen. **Cancel** records
  nothing. Choosing Will Moodie clocks in; the session shows "Client Manager: Will
  Moodie".
- [ ] **A single Client Manager:** deactivate Brad George (Clients → the client). Clock in
  again: the question still appears with only Will Moodie and **Not sure**, neither
  preselected.
- [ ] **Not sure:** clock in with **Not sure**. The session shows no Client Manager;
  History → the session reads "Change Client Manager" with "Currently: Not chosen".
- [ ] **No question:** clocking in on the job whose client does not use Client Managers
  asks nothing. Neither does **Finish workday**, **Clock out of this job only** or
  clocking out in a group.
- [ ] **Airplane mode:** turn airplane mode on and clock in on the Client Manager job.
  The question still lists the names (from the phone's cache). Answer it; the notice
  says "Saved on this phone". Turn airplane mode off: the punch syncs, and the session
  shows the chosen Client Manager. Repeat with **Not sure**.
- [ ] **A name that changed while offline:** while offline, clock in choosing Will Moodie;
  deactivate Will on another device; go online. The clock-in still syncs (nothing is
  rejected) and the session shows no Client Manager.
- [ ] **Switch here:** with the worker clocked in on one job, **Switch here** to the
  Client Manager job. After the travel question, the Client Manager question appears
  for the new job only. Switching to a job that does not use Client Managers asks
  nothing.
- [ ] **Group clock-in:** the lead (or Manager) selects three crew members and taps
  **Clock in**: one question for the whole group, "One answer for the 3 people
  selected". All three sessions show the same Client Manager.
- [ ] **Employee correction:** History → a closed session on the job → **Change Client
  Manager**: "Currently: …", the active names (no Not sure), and a reason. It needs a
  choice, refuses the current one, and checks the reason length. After sending, the
  session's Corrections card shows "Client Manager: Brad George → Will Moodie" as
  waiting; **Withdraw** cancels it (after a confirmation). The button is disabled
  offline.
- [ ] **Manager decision:** Attendance → **Corrections (N waiting)** includes the Client
  Manager request ("Client Manager: Brad George → Will Moodie"); the count goes down on
  Approve/Reject. **Needs review** does not include it. After approval the session shows
  a **Client Manager corrected** badge, separate from "Corrected" and "Lunch corrected".
- [ ] **Direct correction (Manager/Admin):** staff session screen → **Change Client
  Manager**. A confirmation says it applies at once. It is absent on your own sessions
  and for Crew Leaders, and works on a session in an approved or paid payroll run (pay
  is not affected).
- [ ] **Crew-wide correction:** on a session from the group clock-in, the same screen
  offers **Apply to everyone in this clock-in (3)**. Choose it: the note and the
  confirmation say it covers all 3 sessions and that sessions already correct are
  skipped. After applying, the result shows "Changed N sessions" and any skipped names.
  Repeat with one member already on that Client Manager (skipped, listed), then with one
  member having a pending Client Manager request (nothing changes; the message lists
  that person as blocked). A session from an individual clock-in shows no such option.
- [ ] **Invoicing preparation:** Payroll → a run or preview → **By job**: Client → Client
  Manager → Job headings, with the hours and totals of each. Sessions with no choice sit
  under **No Client Manager**, with the hint to fix them by a correction before
  invoicing. Correct them (above), regenerate the draft, and the group disappears. A
  client that does not use Client Managers lists its jobs directly.
- [ ] **TIME LOG:** export the TIME LOG (CSV): a Client Manager column, sorted by Client,
  Client Manager, Job number, Employee, Date, Start; rows with no Client Manager come
  after the named ones for each client, and corrected sessions show the corrected name.
  Pay amounts are the same as before the corrections.

## 14. Job sign-off (Admin) and the approval gate

Needs a payroll period with attendance on at least two job groups (a job with two Client
Managers, plus a session with no Client Manager), an Admin account and a Manager account. For
the gate to apply, the server's `JOB_SIGNOFF_REQUIRED_FROM` must be set to this period's start
(or earlier); with it unset the gate is off and sign-off is optional.

- [ ] **Badges:** Payroll → the period → **By job**. Under Client → Client Manager, each job row
  has a badge: **Not signed off**, and **No Client Manager** on a no-manager group (a hint, not a
  block).
- [ ] **Manager sees badges only:** signed in as the Manager there are no **Sign off** or
  **Revoke** buttons anywhere.
- [ ] **Admin signs off:** as the Admin, **Sign off** on a group. The confirmation shows the job,
  the Client Manager, worked / lunch / travel / payable hours and the **session count**, and no
  dollar amount. After **Sign off** the badge reads **Signed off**. Signing a group that includes
  your own sessions says so ("This sign-off includes your own sessions.").
- [ ] **Preview and draft:** do the same on the period's **preview** (before any run exists),
  then create the draft: the sign-offs are still **Signed off** (the draft changed nothing).
- [ ] **Gate blocks:** with one group unsigned, **Approve** shows "N job groups are not signed
  off…" and lists each blocking group (client · job · Client Manager, its state and hours). **Go
  to group** switches to **By job** with that group open. Nothing is approved.
- [ ] **Changes never blocked, only stale:** as a Manager, correct a session's Client Manager
  (History/Attendance → **Change Client Manager**). The correction goes through. Back in the job
  view, both the old and new groups read **Changed since sign-off**, with **Sign off again**.
  Approving now lists those two groups as stale ("a session was added" / "a session was removed").
  Also check a time correction and a lunch correction on a signed group: both go through and the
  group goes stale. Changing an employee's hourly rate does **not** make a group stale (the draft
  itself asks for **Regenerate**).
- [ ] **Re-sign and approve:** **Sign off again** on each stale group, then **Approve**: the run is
  approved. The first sign-offs appear as revoked ("re-signed") in the server history.
- [ ] **Revoke:** on a current group **Revoke** needs a reason (the button stays disabled while it
  is blank); the badge returns to **Not signed off**.
- [ ] **After approval:** on the approved run **Revoke** is disabled with "The run is approved or
  paid. Reopen it to revoke this sign-off (signing it again is still allowed)." After **Reopen** it
  works. **Sign off again** on a stale group stays available: correct a session's Client Manager on
  the approved run, then re-sign both groups; the run's hours and pay do not change.
- [ ] **Offline:** with airplane mode on, **Sign off**, **Revoke** and **Approve** are disabled
  ("Payroll actions need an internet connection."); nothing is queued.
- [ ] **Readiness:** `python manage.py payroll_readiness --period-start <date>` lists "Job groups
  not signed off, or changed since sign-off" and ends `NOT READY` (exit 1) while the gate applies
  to the period and a group is unsigned; with the gate off it lists them as information and the
  result is unaffected.

## 15. Invoicing (Managers view, Admins manage)

Needs an Admin and a Manager account, a client that uses Client Managers with two active managers
(Jane and Kim), a pay period whose attendance is on a job under that client with sessions for both
managers, the period's **payroll run approved**, and the job groups **signed off** (section 14).
Invoices show **hours only**: no dollar amount, rate or tax appears anywhere on these screens.

- [ ] **Menu and access:** the dashboard has **Invoicing** for the Admin and the Manager (not for a
  Crew Leader or an Employee, who also have no such route). It is no longer "Coming soon".
- [ ] **Periods:** newest first, each with its dates, **Payroll: <status>** and "N drafts · N issued".
  A period from before payroll started in the app is greyed ("Paid before payroll started in this
  app") and can't be opened.
- [ ] **Period view:** one row per client and Client Manager, sorted Client then Manager, each with a
  badge (**No invoice**, **Draft (ready)**, **Draft (blocked)**, **Draft (out of date)**, **Issued
  INV-…**, **Issued: differs from current hours**), the hours, and one line saying what blocks it.
  Hours come from the server: a total may differ from the sum of its displayed lines by 0.01 h per
  line (this is expected).
- [ ] **Can't be invoiced:** a session with no Client Manager, a job with no client yet and an internal
  job each appear under "Can't be invoiced" with the server's fix text, and never stop another row.
- [ ] **Manager is read-only:** signed in as the Manager there is no Build draft, Refresh, Discard,
  Issue or Credit button anywhere, but **Export CSV** works.
- [ ] **Build draft (Admin):** on a row with no invoice, **Build draft** opens the draft. Its header
  says **DRAFT**, with the payroll status; the blockers list is in plain words (payroll not approved,
  groups not signed off or changed); jobs show a subtotal, then lines with date, employee, start and
  finish, Work, Travel, Total and Lunch deducted. **Corrected** and **Prior period** badges appear on
  the right lines. The invoice total is at the bottom.
- [ ] **Refresh and Discard:** **Refresh draft** after signing another group adds its lines.
  **Discard draft** asks first, then returns to the period.
- [ ] **Issue:** while payroll isn't approved or a group isn't signed off, **Issue invoice** is
  disabled and lists why. When ready, the confirmation shows the total hours and the line count and
  says a number will be assigned and the invoice can't be changed. After **Issue** the header shows
  the number (INV-YYYY-NNNN) and the draft actions are gone. Make the state change underneath (re-sign
  a group on another device) and issue again from the stale screen: the server's refusal is shown.
- [ ] **Locks:** with the invoice issued, a Client Manager correction of one of its sessions is
  refused ("on an issued invoice… An Admin must credit the invoice first."), and so is changing the
  job's client.
- [ ] **Full fix flow (device):** issue an invoice for Jane. Find a session that belongs to Kim and
  try the correction: refused. **Credit this invoice** with a reason and **Make a new draft** on: a
  credit note (CRN-…) appears, with a link to it and to the new draft; the original reads **Credited
  by CRN-…** with the reason, and the credit note reads **Credits INV-…** with negative hours. Now the
  correction is allowed. Sign off both groups again (allowed on the approved run). **Refresh** Jane's
  draft, **Build draft** for Kim, then issue both: two new numbers, every session on exactly one
  invoice, and Jane's and Kim's totals add up to the original's.
- [ ] **Credit without a new draft:** turn the switch off: the result says "No new draft was made."
  Credit with the switch on when the manager has no hours left (reject their only session after
  reopening payroll): the credit note is made and the message says the new draft couldn't be made, and
  why. A blank reason keeps the button disabled.
- [ ] **Differs:** reopen the payroll run of a period with an issued invoice: the row and the invoice
  say **differs from current hours** (payroll reopened) and suggest credit and reissue. A credited
  invoice never shows it.
- [ ] **Export CSV:** on a draft, an issued invoice and a credit note, **Export CSV** opens the share
  sheet with a `.csv` file named like `INV-2026-0001_acme-construction_jane-smith_2026-11-22.csv`
  (`DRAFT_…` for a draft, `CRN-…` for a credit note); open it in a spreadsheet: the TIME LOG columns,
  header in row 1, rows sorted Job#, Employee, Date, Start, "Prior period" in Notes, credit note hours
  negative. Check **Android** (Gmail/Drive/Files) and **iOS** (Files/Mail/AirDrop).
- [ ] **Offline:** with airplane mode on, the screens say "Invoicing needs an internet connection.";
  Build draft, Refresh, Discard, Issue, Credit and Export CSV are disabled; nothing is queued.
- [ ] **Large text:** with the system font at the largest size, the line rows (date, employee, times,
  hours) wrap without cutting off, the badges stay readable, and the buttons stay reachable.

## 16. Job clients (Manager, Admin and Crew Leader)

- [ ] **Create with a client:** as a Manager, New job: Kind (Client job by default), a client from
  the search (active clients only; "No client yet" is the default) and a Site. Save: the job's Client
  section shows kind, client, its Client Managers (or "does not use Client Managers") and the site.
  Create another with "No client yet": it shows a **Needs a client** badge. As a Crew Leader the
  Kind control is absent; as an Employee neither Kind nor Client appears.
- [ ] **Edit:** Edit job changes the Site only; there is no client or kind control.
- [ ] **Change without attendance:** Change client on a job with no sessions: the reason reads
  optional; the summary reads "From X to Y"; save and return. The job, the jobs list and Client
  history (newest first, with the reason if given, and the note about current names) are updated.
  Saving the same client again says "No change" and adds no history row.
- [ ] **Change with attendance:** on a job with sessions, the reason is required; saving without
  one is blocked. Switch Kind to Internal (Manager/Admin): the summary reads "...to Internal job";
  switch back to a client job without choosing one: "Choose an active client…".
- [ ] **Refusals:** a job on an issued invoice refuses the change with its message; a Crew Leader
  has no "No client yet" option and no Kind.
- [ ] **Crew Leader:** on a client job they lead, Change client and Client history appear and the
  change works. On a job they do not lead, and on an internal job they lead, Change client is absent.
- [ ] **Jobs to classify:** the Manager and Admin jobs screens show "Jobs to classify (N)" only
  when N is above zero. Rows are in job-number order with site and lead hand. **Set client** and
  **Mark internal** open Change client. Select several, choose one client and a reason, **Apply**:
  each job shows Done, No change or the refusal, and a refusal doesn't stop the others. For a
  Client-Manager client on a job with sessions, the hint about earlier sessions appears.
- [ ] **Filters:** Filters on the jobs list: Client, Kind and "No client yet" narrow the list.
- [ ] **Clock-in:** after classifying a job with a client that uses Client Managers, clocking in on
  it (online, and offline after the next refresh) asks for the Client Manager.
- [ ] **Offline:** Change client, Apply, Set client and Mark internal are disabled with the offline
  message; the cached client is still readable.

## 17. Users (Admin only; ADR 016)

Use a second email address of yours as the person you invite. SES may still be in the sandbox:
verify that address first, or rely on **Share invite link**.

- [ ] **Label:** as an Admin the dashboard entry and screen are **Admin settings** (profile, Users,
  sync, sign-out). As a Manager, Crew Leader and Worker they are still **My Account**, with no
  Users section and no way to open `/admin/users/new`.
- [ ] **Add user (new person):** Add user → email, role (Manager, Crew Leader, Worker; no Admin),
  first and last name, hourly rate (and an employee number). Blank fields are refused with a message
  under each. Save: "Invite sent to <email>", with **Share invite link**, a note that the link is
  single use, its expiry date and to send it only to that person. The list shows the person as
  **Invited**.
- [ ] **Open the link on a phone:** the email arrives (check spam) and its link opens "Set your
  password". A weak password ("password", 5 characters, only digits) is refused with a message; a
  good one shows "Your password is set. Open the EL WorkForce app and sign in with <email>."
- [ ] **Sign in on the app** with that email and password. Before the password was set, signing in
  failed. The list now shows **Active** and the last sign-in.
- [ ] **Used or expired link:** open the same link again: "This link is no longer valid. Ask your
  Admin for a new one." Do the same for an expired one (an invite older than 7 days, or a reset
  older than an hour).
- [ ] **Resend:** for an **Invited** or **Invite expired** person, **Resend invite** shows the
  result again. The new link works and the earlier one no longer does.
- [ ] **Share link:** **Share invite link** opens the system share sheet with a message and the
  link (try Messages or Notes). With the email not sent (turn the mail settings off, or use a
  bad SMTP password), the message reads "The email could not be sent. Share the link instead." and
  Share is the main button. The link works.
- [ ] **Existing employee:** Add user → **Existing employee** → search and pick someone without a
  login: no hourly rate is asked for. An employee who already has a login isn't in the list.
- [ ] **Password reset:** for an **Active** person, **Send password reset** (after the
  confirmation) shows the result. The reset link works for one hour and once, and signs the person
  out of other devices.
- [ ] **Deactivate:** **Deactivate** (the confirmation says they are signed out everywhere). On the
  person's phone, the next request fails and signing in is refused. The list shows
  **Deactivated**. **Reactivate** lets them sign in again with their password.
- [ ] **Refusals:** adding an email that exists shows "An account with this email already exists."
  Admin rows and your own row offer no actions.
- [ ] **Offline:** with airplane mode on, Add user and every action are disabled with "Managing
  users needs an internet connection."

## 18. Job notes (ADR 017)

Use the `seed_demo` data (job DEMO-X1 has notes) or two real phones on one job. What each person may
do comes only from the server; nothing is decided in the app.

- [ ] **Entry:** an assigned user's job detail shows **Notes (N)**; **Open notes** opens the list,
  newest first, each note with its author, time and (when edited) "Edited by <name> at <time>".
  A Crew Leader who can see the job but is not assigned has no Notes section.
- [ ] **Add:** **Add note** shows a counter up to 2,000 and stops typing there. An empty or
  whitespace-only note can't be added. Line breaks are kept.
- [ ] **Conflict (two phones, same job and note):** both open the notes; phone A edits and saves;
  phone B (still on the old text) edits and saves. B sees "Someone else changed this note" with A's
  text and B's. **Re-apply my edit** saves on top of A's version; **Discard my edit** drops it.
  Nothing is overwritten silently.
- [ ] **Delete:** **Delete** asks for confirmation; the note leaves everyone's list after a
  refresh. A phone still showing it that then taps Edit sees "This note was deleted." and the list
  refreshes.
- [ ] **Assignment ends:** a Manager ends one person's assignment on the job. On that person's
  phone, the next refresh shows "You no longer have access to this job’s notes." and Notes
  disappears from the job (for an Employee the job itself disappears). Their old notes stay, under
  their name, for the people still assigned.
- [ ] **Manager (not assigned):** reads every job's notes and has **Delete** only: no Add, no Edit.
  Delete works. When assigned to the job, the same Manager can add and edit.
- [ ] **Refused write:** end a person's assignment while their notes screen is open: their next
  Edit or Add shows the message and the list refreshes.
- [ ] **Offline:** with airplane mode on, the notes list still opens from the last time it was
  online ("Offline: showing notes from <time>."). Add note, Edit and Delete are disabled with
  "Changing notes needs an internet connection." Nothing is queued: after reconnecting, nothing
  appears that was typed offline.
