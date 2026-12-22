# Testing the layout on phones and tablets

A desktop browser window narrowed to 375px is not a phone: it has a mouse, no device
pixel ratio of 2 or 3, and no touch. The audit below drives a real Chromium with a mobile
viewport, touch enabled and a 2x scale factor, and checks every screen for the defect
that matters most.

## What it checks

`document.documentElement.scrollWidth` against `clientWidth`, plus every element whose
right edge passes the viewport. If anything overflows, the page scrolls sideways on a
phone -- which is the failure people actually notice, and the one that is invisible when
you develop on a laptop.

It cannot tell you that a screen is cramped, that text is too small, or that a control is
awkward to reach with a thumb. It writes screenshots to `/tmp/shots` for that.

## Running it

Three terminals.

    # 1. API, with a seeded admin and a throwaway database
    cd backend
    DPS_ENV_FILE="" SECRET_KEY="local-preview-secret-key-with-more-than-thirty-two-chars" \
    ENVIRONMENT=test DATABASE_URL="sqlite+aiosqlite:///./preview.db" AUTO_CREATE_SCHEMA=true \
    DEFAULT_ADMIN_EMAIL="admin@dps.edu.pk" DEFAULT_ADMIN_PASSWORD="PreviewPassword123!" \
    CORS_ORIGINS="http://localhost:4173,http://127.0.0.1:4173" \
    STORAGE_PROVIDER=local STORAGE_ROOT=./preview_storage \
    TRANSCRIPTION_PROVIDER=deterministic-test SUMMARIZATION_PROVIDER=deterministic-test \
    FORM_EXTRACTION_PROVIDER=deterministic-test RATE_LIMIT_ENABLED=false \
    .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

    # 2. Front end, built against that API and served WITH SPA FALLBACK.
    #    A plain `python -m http.server` returns 404 for /login and every other client
    #    route, and the audit then silently measures an error page.
    cd frontend
    VITE_API_BASE_URL="http://127.0.0.1:8000" npm run build
    npx serve -s dist -l 4173      # any server with SPA fallback

    # 3. The audit
    cd frontend && node scripts/mobile-audit.mjs

CORS is matched on the exact origin: serving on `127.0.0.1` while `CORS_ORIGINS` names
`localhost` makes every request fail and the audit measures the login screen for every
page. Both are listed above for that reason.

## Current result

iPhone (375x812) and iPad (768x1024), across dashboard, interviews, candidates and
notifications: `scrollWidth === clientWidth` everywhere, with no overflowing elements.

## What is not covered

- Real iOS Safari and real Android Chrome. Chromium with a mobile viewport is close, not
  identical; Safari's handling of `env(safe-area-inset-*)` and of the virtual keyboard in
  particular needs a real device.
- Right-to-left Urdu text in the transcript view, which needs a real Urdu transcript.
- The interview workspace, which needs an interview with a recording already processed.
