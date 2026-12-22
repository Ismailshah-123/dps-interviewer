import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)


// Register the service worker so the app can be installed to a home screen. It caches
// nothing by design -- see public/sw.js for why that matters for children's records.
// Registration failure is ignored: it costs the install prompt, nothing else, and an
// error at startup would be alarming out of proportion to what was lost.
if ('serviceWorker' in navigator && import.meta.env.PROD) {
  window.addEventListener('load', () => {
    void navigator.serviceWorker.register('/sw.js').catch(() => {})
  })
}
