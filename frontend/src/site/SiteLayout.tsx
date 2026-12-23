import type { ReactNode } from 'react'

import { useDisplaySettings } from '../useDisplaySettings'

/**
 * The frame around every buyer page: the organisation's name, two links, and a footer.
 *
 * Until the organisation goes live a note says payments are only tests, so nobody mistakes a
 * rehearsal for a real sale.
 */
export default function SiteLayout({ children }: { children: ReactNode }) {
  const settings = useDisplaySettings()
  const name = settings.tenant_name || 'Tickets'
  return (
    <div className="site">
      {settings.live === false && (
        <p className="site-preview" role="note">
          Preview: this site is not live yet, so payments here are tests and no real money moves.
        </p>
      )}
      <header className="site-header">
        <a className="site-brand" href="/site">
          {name}
        </a>
        <nav aria-label="Site">
          <a href="/site">Events</a>
          <a href="/site/my-tickets">Find my tickets</a>
        </nav>
      </header>
      <div className="site-body">{children}</div>
      <footer className="site-footer">
        <span>{name}</span>
        {settings.support_email && (
          <span>
            Questions? <a href={`mailto:${settings.support_email}`}>{settings.support_email}</a>
          </span>
        )}
      </footer>
    </div>
  )
}
