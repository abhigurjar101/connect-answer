# Accounts and admin: test it yourself

A hands-on walk through everything in the accounts work: registration, sign-in, organization setup, invitations, and the staff portal. It takes about 25 minutes.

## Before you start

You need three things running on this machine, and two inboxes you can read.

The commands are for PowerShell, one terminal window each, run from the repository root. Open a new terminal window for them.

They start the programs straight from `.venv`, not through `uv run`. On this machine `uv run` from one PowerShell window judged the environment broken and began deleting it while the API was using it. If that happens, stop every `connect-api`, `connect-continuous-worker`, and `connect-scheduler` process, then run `uv sync --python 3.12 --all-packages`. `scripts\setup\diagnose-uv.ps1` prints what a terminal and `uv` see, and changes nothing.

**1. The API**, with local staff sign-in switched on:

```powershell
$env:CONNECT_ENV = "local"; $env:CONNECT_AUTH_DEV_BYPASS = "true"; $env:CONNECT_CORS_ORIGINS = "http://localhost:4173"; & .\.venv\Scripts\connect-api.exe
```

**2. The worker.** It sends real email through the Microsoft 365 mailbox in `.env`. Leave it running:

```powershell
$env:CONNECT_ENV = "local"; $env:CONNECT_WEB_BASE_URL = "http://localhost:4173"; & .\.venv\Scripts\connect-continuous-worker.exe
```

It prints `worker.started` once, then one `outbox.publish` line for each email it sends.

**3. The web app**, built and served on port 4173:

```powershell
corepack pnpm --filter "@connect/web" build
```

```powershell
corepack pnpm --filter "@connect/web" preview
```

In Git Bash the same settings go in front of the command instead, for example `CONNECT_ENV=local CONNECT_WEB_BASE_URL="http://localhost:4173" uv run connect-continuous-worker`.

**Inboxes.** Use a real address of yours as the owner, and a second one as the invited user. With Microsoft 365 or Gmail you can use plus addresses that land in the same inbox, such as `you+owner@...` and `you+member@...`. Emails come from the address in `CONNECT_EMAIL_FROM`. Check junk if one does not arrive within a minute.

Use a throwaway password of 12 or more characters. Do not use a real one.

## A. Register and sign in

| # | Do this | You should see |
| --- | --- | --- |
| A1 | Open `http://localhost:4173/app` | You are sent to `/login` |
| A2 | Open `/register`. Press **Register organization** with the form empty | Seven red messages. The cursor is in the first field |
| A3 | Type a password of `short` | The three password rules stay unticked |
| A4 | Fill the six fields with your owner address, choose **Clinic**, tick the terms box, and register | "Check your email", with your address shown |
| A5 | Press **Send the link again** | "If that address can receive a link, a new one is on its way." |
| A6 | Go to `/login` and sign in before opening any email | The "Check your email" screen again, not the workspace |
| A7 | Open the newest verification email and click the link | `/login` with "Your email is verified." The address bar shows no token |
| A8 | Click the older verification link from A4 | "This link isn't valid any more" |
| A9 | Sign in with a wrong password | "Email or password is incorrect." |
| A10 | Sign in with the right password. Press Enter instead of clicking | The workspace: "Welcome! Complete your organization setup", 0% |
| A11 | Open `/login` again in the same tab | You are sent straight back to `/app` |

## B. Set up the organization

| # | Do this | You should see |
| --- | --- | --- |
| B1 | Look at the checklist | Profile and Branches marked Required and Pending. Users Pending with **Skip for now**. Three sections "With our team". **Request go-live** is greyed out |
| B2 | Open **Organization profile**. Enter only a legal name and save | "Draft saved." |
| B3 | Enter a Tax ID of `123` and save | "Enter the Tax ID (EIN) as nine digits." |
| B4 | Enter Tax ID `12 3456789`, NPI `1234567890`, and save | "Enter a valid 10-digit NPI." |
| B5 | Change the NPI to `1234567893`, add street, city, state `va`, ZIP `22030`, and save | "Saved. This section is complete." Tax ID shows as `12-3456789` and state as `VA` |
| B6 | Reload the page | You are still signed in and the values are still there |
| B7 | Open **Branches**. Add "Main Office" with an address | It appears in the list. The form empties |
| B8 | Press **Edit**, change the name, save. Add a second branch, then **Remove** it | The rename shows. The second branch is gone after you confirm |
| B9 | Go back to **Setup** | Profile and Branches Completed. Progress 67% |

## C. Invite a user

| # | Do this | You should see |
| --- | --- | --- |
| C1 | Open **Users**. Invite your second address as **Member** | "Invitation sent." It appears under Open invitations |
| C2 | Invite the same address again | "An invitation is already open for this address. Resend it instead." |
| C3 | Press **Resend** | "A new link was sent. The old link no longer works." |
| C4 | Sign out. Open the **first** invitation email and click its link | "This invitation isn't valid any more" |
| C5 | Open the **second** invitation email and click its link | "Join (your organization)", invited as a Member, with your second address shown |
| C6 | Press **Accept invitation** with the form empty | Three messages: name, password, terms |
| C7 | Fill in a name and password, tick the box, accept | `/login` with "You joined (your organization)." |
| C8 | Sign in as the invited user | The setup page, with no **Users** tab and no **Request go-live** button |
| C9 | Open **Organization profile** as the invited user | The fields are greyed out and there is no Save button |
| C10 | Sign out and sign in as the owner. Open **Users** | Both people listed. The owner shows "Tenant Administrator (owner)" with no controls |
| C11 | Change the member's role to Tenant Administrator, then back to Member | "Role updated." each time |

## D. Request go-live

| # | Do this | You should see |
| --- | --- | --- |
| D1 | On **Setup**, press **Request go-live** | A banner: "Sent for approval." The button is gone. Progress 100% |

## E. Staff portal

Local staff sign-in has a role picker at the top right. It starts as `Staff.SuperAdmin`.

| # | Do this | You should see |
| --- | --- | --- |
| E1 | Open `/admin` | "Tenants", opened on **Waiting for approval** with a count of 1 and your organization listed |
| E2 | Search for `zzz` | "No organizations match." Clear the search to get it back |
| E3 | Open your organization | Its profile, branches, both people, setup at 100%, and buttons: Approve, Return for changes, Suspend, Archive |
| E4 | Press **Approve**, leave the reason empty, confirm | "Give a reason of at least a few words." |
| E5 | Enter a reason and confirm | Status **Active**. "Approve: done and recorded in the audit log." A History entry with your reason |
| E6 | Check the owner inbox | "Your organization is approved on Connect Answer" |
| E7 | Change the role picker to `Staff.Support` | The action buttons disappear. **Audit log** says your role cannot read it |
| E8 | Change the picker to `Staff.Admin` and open the organization | Suspend is offered. Archive is not |
| E9 | **Suspend** it with a reason | Status **Suspended** |
| E10 | In another tab, signed in as the owner, reload `/app` | "This organization is suspended." No section tabs |
| E11 | Back in `/admin`, **Reactivate** it with a reason | Status **Active**. The owner's `/app` works again after a reload |
| E12 | Open **Audit log** | Three entries, newest first: who, what, and your reasons. The organization name links to its page |

## F. Staff invites an organization

| # | Do this | You should see |
| --- | --- | --- |
| F1 | In `/admin`, open **Invitations**. Invite a third address with an organization name, a type, and a reason | "Invitation sent." It is listed as waiting |
| F2 | Invite your owner address | "This address already has an account. They can sign in instead." |
| F3 | Open the invitation email and click the link | The register form, headed "You're invited", with organization, type, and email filled in. The email cannot be edited |
| F4 | Complete name, phone, password, terms, and register | `/login` with "Your organization is registered." No verification email is needed |
| F5 | Sign in with that account | The setup page for the new organization, at 0% |
| F6 | In `/admin` **Invitations** | The invitation shows "Registered" |

## G. Forgot password

| # | Do this | You should see |
| --- | --- | --- |
| G1 | Sign out. On `/login` press **Forgot password?**, enter the owner address | "Check your email" |
| G2 | Do the same with an address that has no account | The same screen. No email arrives |
| G3 | Open the reset email, click the link, enter `weak` | "Your password doesn't meet every requirement yet." |
| G4 | Enter a new strong password and save | `/login` with "Your password is changed." |
| G5 | Sign in with the old password, then the new one | Refused, then accepted |
| G6 | Check the owner inbox | "Your Connect Answer password was changed" |
| G7 | Click the reset link again | "This link isn't valid any more" |

## H. Limits

| # | Do this | You should see |
| --- | --- | --- |
| H1 | On `/login`, enter a wrong password five times for one address, then the right one | "Too many attempts. Wait a few minutes and try again." It clears after 15 minutes, or at once after a password reset |

## I. On a phone

Open the pages on a phone, or narrow the browser window to phone width.

| # | Check | You should see |
| --- | --- | --- |
| I1 | `/register`, `/login`, `/app`, `/app/users`, `/admin` | No sideways scrolling. Every button and link is easy to tap |
| I2 | Tab through `/register` with the keyboard | Focus moves field by field in order, and you can see where it is |

## Cleaning up

The accounts and organizations you created stay in the local database. They are harmless. An account that never verified is removed by the scheduler after seven days. Audit log entries cannot be deleted from the application.

## What this script does not cover

- **Microsoft sign-in for staff.** The steps above use local staff sign-in. Real sign-in needs the Entra settings in `AIDocs/09-Deployment/Runbooks/website-release.md`.
- **Automated browser tests.** There are none yet.

## Automated checks

```powershell
.\scripts\setup\test-db.ps1 start
$env:CONNECT_TEST_DATABASE_URL = (.\scripts\setup\test-db.ps1 url)
uv run pytest
```

Expect 311 passed. Without the test database, expect 280 passed and 31 skipped.
