# User Guide

For teachers, interviewers, principals and reviewers.

---

## Signing in

Use the email your school administrator invited. After five wrong passwords the account
locks for 15 minutes — wait, or ask your administrator.

If you were sent an invitation link, you set your own password when you accept it. The
link expires after 7 days.

---

## Conducting an interview (Interviewer)

### 1. Open the interview

**Dashboard → Assigned interviews.** You see only interviews assigned to you.

### 2. Record consent — required

Recording is blocked until consent is confirmed. This is not a formality the system lets
you skip.

### 3. Record

Press record. The browser will ask for microphone permission the first time; if you
decline, recording cannot start.

While recording you can see the elapsed duration, and pause and resume where your browser
supports it.

**Do not close the tab while recording.** The recording lives in the browser until it is
uploaded, and closing the tab loses it. There is currently no recovery for this.

### 4. Upload

Upload starts when you stop. Keep the tab open until it finishes. The file is checked on
arrival — its real content must match its declared type — and a checksum is stored, so a
truncated upload is rejected rather than silently accepted.

### 5. Wait for processing

Transcription and summarisation run in the background.

If the system has been idle it may take a minute to wake up before processing starts.
**Nothing is lost while you wait** — the work is queued and resumes on its own.

If a step fails, the recording and the interview are kept and the step can be retried. You
will not lose the interview because the AI was unavailable.

### 6. Correct the transcript

Read it against what was said and fix errors. Both the original and your corrected version
are kept, along with who changed it and when — your corrections are recorded as yours, not
silently merged.

### 7. Confirm the form

The AI pre-fills fields from the transcript, with the supporting excerpt attached. Confirm
each field you agree with and edit the rest.

**Treat every pre-filled field as a draft.** It is your assessment, not the model's.

### 8. Submit

Once submitted, you cannot edit the evidence — that is what makes a submission meaningful.
If a correction is requested you get edit access back for that round.

---

## Reviewing an interview (Principal or Reviewer)

You see interviews that have reached review. For each one you can read the transcript, the
AI summary, and the interviewer's own observations.

Then: **approve**, **reject**, or **request a correction** with remarks explaining what
needs fixing.

**You cannot edit the transcript or the form.** If something is wrong, send it back as a
correction request. This is deliberate: a reviewer who can rewrite the evidence is not
reviewing it.

Only a principal can finalize — which generates the report.

---

## Reports

A finalized interview produces a PDF: school branding, candidate details, interview date,
interviewer, the questions and answers, the AI summary, the interviewer's assessment, and
the approval decision with who made it.

Reports support English and Urdu. Only authorized staff can download them, and every
download is recorded.

---

## If something goes wrong

| Problem | What to do |
|---|---|
| "Microphone unavailable" | Check your browser's microphone permission for the site, then reload |
| Upload failed | Stay on the page and retry. Do not re-record first — a duplicate is detected by checksum, so retrying is safe |
| Processing stuck | Wait a few minutes; the system may be asleep. If still stuck, tell your administrator — the job can be retried without re-recording |
| "Interview not found" | Either it does not exist or it is not yours. Interviews are visible only to the people assigned to them |
| Signed out unexpectedly | Sessions are short by design. Sign in again; nothing you submitted is lost |
| "Too many requests" | Wait a minute. Repeated rapid attempts are throttled |

---

## What is recorded about you

Your logins, the interviews you work on, the transcript corrections you make, and the
decisions you take. This is an institutional record and it cannot be altered or deleted
afterwards — including by an administrator.

Your password is never stored, only an irreversible hash of it. Nobody at the school can
read it.
