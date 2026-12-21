# Administrator Guide

For school administrators. For day-to-day operational commands see `OPERATIONS_RUNBOOK.md`.

---

## Roles

Six roles. Full matrix in `ROLE_PERMISSION_MATRIX.md`.

| Role | In one sentence |
|---|---|
| **School Administrator** | Runs the school on the platform: staff, branches, templates, settings, retention |
| **Principal** | Reviews submitted interviews and approves, rejects or requests corrections |
| **HR Manager** | Runs recruitment: registers candidates, schedules interviews, assigns interviewers |
| **Teacher / Interviewer** | Conducts interviews, records audio, corrects transcripts, submits for review |
| **Reviewer** | Reviews what they are assigned, within narrower authority than a principal |
| **Super Administrator** | Platform operator, not school staff. Onboards schools; holds no access to interview content |

### Two separations to understand

**A principal cannot edit the evidence they judge.** They can read transcripts and forms
but not change them. If a transcript is wrong, it goes back to the interviewer as a
correction request. This is deliberate and not configurable — it is what makes an approval
mean something.

**An interviewer cannot approve their own work.** They submit; someone else decides.

---

## Adding staff

1. **Staff Management → Invite**, or `POST /organizations/me/invitations`
2. Choose the email and role
3. The system returns an invitation token **once**

Send the token to the person **out of band** — a separate email, in person, however you
normally share something sensitive. It is a credential: anyone holding it can create an
account in your school in that role.

The token expires in **7 days**. If it is lost, revoke the invitation and issue a new one;
it cannot be retrieved.

You **cannot** grant Super Administrator. Platform authority is not a school's to hand out.

## Removing staff

Deactivate the person's membership. This takes effect on their **next request** — not when
their session expires. Someone removed mid-session loses access immediately.

---

## Branding

**School Settings** sets the school name, logo, primary and secondary colour, and contact
details. These appear on reports.

One school's branding never appears on another school's reports. That is enforced by the
tenancy layer, not by configuration you could get wrong.

---

## Retention

Two windows, both configurable per school:

| | Platform default | DPS policy in the specification |
|---|---|---|
| Recordings | 365 days | ~1 week |
| Reports | 365 days | ~2–3 months |

**The defaults are deliberately long.** Shortening a window deletes real records, so the
platform will not do that on your behalf. Set the windows you actually want.

> **Automatic deletion is currently switched off.** Until it is enabled, nothing is deleted
> on a schedule. Turning it on is a deliberate decision, and it should follow a dry run.

### Legal hold

An interview under legal hold is **exempt from every retention sweep**, whatever the window
says. Use it for anything under dispute, complaint or a preservation obligation. Currently
set directly in the database; there is no screen for it yet.

---

## Audit history

Every significant action is recorded: interview creation, recording upload, transcript
edits, submissions, approvals, rejections, report generation and download, staff changes,
role changes and data deletion.

**Audit records cannot be edited or deleted — by anyone, including you, including a
Super Administrator.** This is enforced in the database itself, which is what makes the log
usable as evidence rather than as a convenience.

Audit entries never contain passwords, tokens or full transcripts.

---

## What the AI does and does not do

**Does:** transcribe the recording, draft a structured summary, pre-fill form fields with
transcript evidence attached.

**Does not:** decide anything. It cannot approve or reject a candidate, and it does not
produce personality or psychological assessments. Every generated field is a draft that a
human confirms, and the original transcript is kept so you can check any claim against what
was actually said.

If the AI is unavailable, the recording and the interview are preserved and the processing
step is marked for retry. **An AI failure never costs you an interview.**

> **Urdu and mixed Urdu-English transcription quality has not been measured** against real
> recordings. Treat Urdu transcripts as drafts needing closer review until an evaluation
> with authorised sample audio has been done.
