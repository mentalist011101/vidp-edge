import { Link, NavLink, Outlet } from 'react-router'

/** En-tête, contenu de la page, pied. */
export function MiseEnPage() {
  return (
    <div className="flex min-h-screen flex-col">
      <a
        href="#contenu"
        className="sr-only focus:not-sr-only focus:fixed focus:top-4 focus:left-4 focus:z-50 focus:rounded-btn focus:bg-ink focus:px-4 focus:py-2 focus:text-sm focus:text-paper"
      >
        Aller au contenu
      </a>
      <header className="sticky top-0 z-40 border-b border-rule bg-paper/85 backdrop-blur">
        <div className="shell flex h-16 items-center justify-between gap-4">
          <Link to="/" className="group flex items-baseline gap-3">
            <span className="font-display text-xl font-extrabold tracking-[-0.03em]">
              VidP<span className="text-ember">-</span>Edge
            </span>
            <span className="label-mono hidden text-ink-faint sm:inline">Edge → Cloud</span>
          </Link>
          <nav aria-label="Navigation principale">
            <NavLink
              to="/"
              end
              className={({ isActive }) =>
                `rounded-full px-3.5 py-2 text-[0.8125rem] transition-colors duration-200 ${
                  isActive ? 'bg-ink text-paper' : 'text-ink-soft hover:bg-ink/5 hover:text-ink'
                }`
              }
            >
              Vidéos
            </NavLink>
          </nav>
        </div>
      </header>
      <main id="contenu" className="flex-1">
        <Outlet />
      </main>
      <footer className="border-t border-rule">
        <div className="shell flex flex-wrap items-center justify-between gap-2 py-6 text-ink-faint">
          <span className="label-mono">VidP-Edge · pipeline vidéo adaptatif</span>
          <span className="eyebrow text-[0.95rem]">Analysé à la périphérie, lu depuis le Cloud.</span>
        </div>
      </footer>
    </div>
  )
}
