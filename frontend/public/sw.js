/*
 * Service worker that deliberately caches NOTHING.
 *
 * It exists for one reason: a browser will not offer "install" without a service worker
 * that handles fetch. This one handles fetch by doing exactly what the browser would
 * have done anyway.
 *
 * Why no caching, when caching is the usual point of a service worker:
 *
 *   This application handles recordings, transcripts and assessments of CHILDREN. A
 *   cache is data at rest on a shared staff phone or tablet, outside the session, outside
 *   the retention policy that deletes recordings on schedule, and outside the audit log
 *   that records who read what. Caching an API response would quietly undo all three.
 *
 *   An app-shell cache is tempting and still wrong here. It is the standard cause of a
 *   user running a version of the front end that no longer matches the API, and the
 *   symptom -- a screen that fails for one person and works for everyone else -- is
 *   miserable to diagnose from a school office.
 *
 * So: installable, launches from the home screen without browser chrome, and stores
 * nothing. Offline use is NOT supported, and should not be added without deciding what
 * happens to a recording captured offline on a device that is then lost.
 */

self.addEventListener('install', () => self.skipWaiting())

self.addEventListener('activate', (event) => {
  // Remove anything a previous version of this file may have cached, so enabling caching
  // and then reverting cannot leave data behind on a staff device.
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  )
})

self.addEventListener('fetch', () => {
  // No respondWith: the request goes to the network exactly as it otherwise would.
})
