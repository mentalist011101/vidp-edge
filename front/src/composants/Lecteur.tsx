// Version allégée de hls.js : sans sous-titres intégrés, pistes audio multiples ni DRM.
import Hls from 'hls.js/light'
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from 'react'

export interface CommandesLecteur {
  /** Aller à l'instant `t` (secondes) et lancer la lecture. */
  allerA(t: number): void
  /** Aller au bord du direct (vidéo en cours). */
  allerAuDirect(): void
}

interface Props {
  /** Liste maîtresse HLS (`maitre.m3u8`, F6). */
  source: string
  /** Appelé pendant la lecture avec la position courante (secondes). */
  surTemps?: (t: number) => void
  ref?: Ref<CommandesLecteur>
}

/**
 * Lecteur vidéo HLS : hls.js (inclus dans l'application, D12), ou lecture native sur Safari.
 * Une vidéo en cours démarre au début (S3-3 : elle se lit depuis le début) ; « Aller au direct »
 * rejoint le bord du direct.
 */
export function Lecteur({ source, surTemps, ref }: Props) {
  const video = useRef<HTMLVideoElement>(null)
  const hls = useRef<Hls | null>(null)
  const [erreur, setErreur] = useState<string | null>(null)

  useImperativeHandle(ref, () => ({
    allerA(t: number) {
      const v = video.current
      if (!v) return
      v.currentTime = t
      void v.play().catch(() => undefined)
    },
    allerAuDirect() {
      const v = video.current
      if (!v) return
      const bord = hls.current?.liveSyncPosition ?? (Number.isFinite(v.duration) ? v.duration : null)
      if (bord !== null && bord !== undefined) v.currentTime = bord
      void v.play().catch(() => undefined)
    },
  }))

  useEffect(() => {
    const v = video.current
    if (!v) return
    setErreur(null)
    if (Hls.isSupported()) {
      const instance = new Hls({ startPosition: 0 })
      hls.current = instance
      let reprises = 0
      instance.on(Hls.Events.ERROR, (_evt, donnees) => {
        if (!donnees.fatal) return
        // Une coupure du réseau ou un segment illisible : on retente avant d'abandonner.
        if (reprises < 3 && donnees.type === Hls.ErrorTypes.NETWORK_ERROR) {
          reprises += 1
          instance.startLoad()
        } else if (reprises < 3 && donnees.type === Hls.ErrorTypes.MEDIA_ERROR) {
          reprises += 1
          instance.recoverMediaError()
        } else {
          setErreur('La vidéo ne peut pas être lue pour le moment.')
        }
      })
      instance.on(Hls.Events.FRAG_LOADED, () => {
        reprises = 0
      })
      instance.loadSource(source)
      instance.attachMedia(v)
      return () => {
        instance.destroy()
        hls.current = null
      }
    }
    if (v.canPlayType('application/vnd.apple.mpegurl')) {
      v.src = source
      return () => {
        v.removeAttribute('src')
        v.load()
      }
    }
    setErreur('Ce navigateur ne sait pas lire le format HLS.')
  }, [source])

  return (
    <div className="relative overflow-hidden rounded-card bg-night shadow-hard">
      <video
        ref={video}
        controls
        playsInline
        className="aspect-video w-full bg-night"
        onTimeUpdate={(e) => surTemps?.(e.currentTarget.currentTime)}
        aria-label="Lecteur vidéo"
      />
      {erreur && (
        <p
          role="alert"
          className="absolute inset-x-0 bottom-0 bg-night/90 px-4 py-3 text-sm text-white/80"
        >
          {erreur}
        </p>
      )}
    </div>
  )
}
