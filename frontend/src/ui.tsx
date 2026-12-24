import type { ReactNode } from 'react'

/** A "back" link shown above a detail page. Goes to the list the user came from. */
export function BackLink({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" className="back" onClick={onClick}>
      <span aria-hidden="true">←</span> {children}
    </button>
  )
}

/** The title row of a screen, with room for buttons on the right. */
export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string
  subtitle?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {subtitle && <p className="subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </header>
  )
}

/** A white card with a heading, used to group one task on a page. */
export function Panel({
  title,
  hint,
  children,
}: {
  title: string
  hint?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="panel">
      <h2>{title}</h2>
      {hint && <p className="hint">{hint}</p>}
      {children}
    </section>
  )
}

/** A small coloured label such as "Published" or "Draft". */
export function Badge({
  tone = 'neutral',
  children,
}: {
  tone?: 'neutral' | 'good' | 'warn' | 'bad'
  children: ReactNode
}) {
  return <span className={`badge ${tone}`}>{children}</span>
}

/** Shows a success or error message at the top of a screen. */
export function Notices({ message, error }: { message?: string; error?: string }) {
  return (
    // Fixed at the bottom of the window, next to the Save buttons, so it is seen without scrolling.
    (message || error) && (
      <div className="toast-area">
        {message && <p role="status">{message}</p>}
        {error && <p role="alert">{error}</p>}
      </div>
    )
  )
}

/**
 * A popup that asks "are you sure?" before something that cannot be undone.
 *
 * Pressing Escape or "Keep it" closes it without doing anything.
 */
export function ConfirmDialog({
  title,
  children,
  confirmLabel = 'Yes, delete',
  cancelLabel = 'Keep it',
  tone = 'danger',
  confirmDisabled = false,
  onConfirm,
  onCancel,
}: {
  title: string
  children: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  /** "danger" for things that destroy; "primary" for ordinary confirmations. */
  tone?: 'danger' | 'primary'
  /** True until the user has given everything the action needs. */
  confirmDisabled?: boolean
  onConfirm: () => void
  onCancel: () => void
}) {
  return (
    <div
      className="overlay"
      onKeyDown={(e) => e.key === 'Escape' && onCancel()}
      onClick={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title}>
        <h2>{title}</h2>
        <div className="dialog-body">{children}</div>
        <div className="form-actions">
          <button
            type="button"
            className={tone === 'danger' ? 'danger' : undefined}
            disabled={confirmDisabled}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
          <button type="button" className="secondary" autoFocus onClick={onCancel}>
            {cancelLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
