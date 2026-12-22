import { useRef, useState } from 'react'
import { cn } from '@/lib/utils'

/**
 * The school crest, given depth.
 *
 * The 3D here is deliberately restrained. This application holds recordings and
 * assessments of children, and a crest that spins or bounces reads as a toy -- staff
 * trust a tool that behaves like a record system. So: a fixed, shallow tilt, a soft
 * drop shadow, a rim that catches light, and on a pointer device a small parallax that
 * follows the cursor. No animation runs on its own, and none runs at all for anyone who
 * has asked for reduced motion.
 *
 * The crest image is supplied by the school. Until one is configured this renders a
 * plain monogram rather than an approximation of the real crest: a blurred or
 * hand-redrawn version of a school's emblem looks worse than no emblem, and it is not
 * ours to redraw.
 *
 * Set VITE_SCHOOL_CREST_URL to the crest (a transparent PNG at 512px, or an SVG) to use
 * it. Anything the <img> cannot load falls back to the monogram, so a broken path never
 * leaves an empty space where the identity should be.
 */

const CREST_URL = import.meta.env.VITE_SCHOOL_CREST_URL as string | undefined

export function SchoolCrest({
  size = 40,
  className,
  interactive = true,
}: {
  size?: number
  className?: string
  /** Parallax follows the pointer. Off for small marks, where it is only noise. */
  interactive?: boolean
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [tilt, setTilt] = useState({ x: 0, y: 0 })
  const [failed, setFailed] = useState(false)

  const showCrest = Boolean(CREST_URL) && !failed

  function onMove(event: React.PointerEvent) {
    // Coarse pointers are touch: there is no hover to follow, and reacting to a tap
    // makes the crest twitch under the finger.
    if (!interactive || event.pointerType !== 'mouse') return
    const box = ref.current?.getBoundingClientRect()
    if (!box) return
    const px = (event.clientX - box.left) / box.width - 0.5
    const py = (event.clientY - box.top) / box.height - 0.5
    // Capped at 10 degrees. Beyond that the crest looks like it is falling over.
    setTilt({ x: -py * 10, y: px * 10 })
  }

  return (
    <div
      ref={ref}
      className={cn('school-crest', className)}
      style={{ width: size, height: size, perspective: size * 6 }}
      onPointerMove={onMove}
      onPointerLeave={() => setTilt({ x: 0, y: 0 })}
    >
      <div
        className="school-crest__body"
        style={{
          transform: `rotateX(${6 + tilt.x}deg) rotateY(${-8 + tilt.y}deg)`,
        }}
      >
        {showCrest ? (
          <img
            src={CREST_URL}
            alt=""
            width={size}
            height={size}
            className="school-crest__image"
            onError={() => setFailed(true)}
            draggable={false}
          />
        ) : (
          <div className="school-crest__monogram" style={{ fontSize: size * 0.3 }}>
            DPS
          </div>
        )}
        <span className="school-crest__sheen" aria-hidden="true" />
      </div>
    </div>
  )
}
