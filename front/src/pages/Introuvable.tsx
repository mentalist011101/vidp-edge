import { Link } from 'react-router'

export function Introuvable() {
  return (
    <div className="shell py-16">
      <p className="eyebrow">Erreur 404</p>
      <h1 className="mt-2 text-4xl">Page introuvable</h1>
      <Link to="/" className="label-mono mt-6 inline-block text-rust hover:underline">
        ← Toutes les vidéos
      </Link>
    </div>
  )
}
