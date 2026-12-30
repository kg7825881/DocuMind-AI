import { type ReactNode, useId, useLayoutEffect, useRef, useState } from 'react'
import { explain } from '../api/errors.ts'
import { Button, type Variant } from './Button.tsx'
import { Problem } from './Notice.tsx'

/**
 * A modal window. The browser's own element keeps the focus inside, closes on Escape and
 * returns the focus afterwards, without a library that would need inline styles.
 */
export function Dialog({
  title,
  onClose,
  children,
}: {
  title: string
  onClose: () => void
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const heading = useId()
  useLayoutEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-labelledby={heading}
      onClose={() => {
        if (!ref.current?.open) onClose()
      }}
      className="m-auto max-h-[90dvh] w-[min(36rem,calc(100vw-2rem))] overflow-y-auto rounded-lg bg-paper p-6 text-ink"
    >
      <div className="mb-4 flex items-start justify-between gap-4">
        <h2 id={heading} className="text-xl font-bold">
          {title}
        </h2>
        <Button variant="quiet" className="-my-1" onClick={onClose}>
          Close
        </Button>
      </div>
      {children}
    </dialog>
  )
}

/** Asks before something that is hard to undo. Stays open, with the reason, if it fails. */
export function ConfirmDialog({
  title,
  children,
  action,
  variant = 'danger',
  onConfirm,
  onClose,
}: {
  title: string
  children: ReactNode
  action: string
  variant?: Variant
  onConfirm: () => Promise<unknown>
  onClose: () => void
}) {
  const [isBusy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  async function confirm() {
    setBusy(true)
    setError(null)
    try {
      await onConfirm()
      onClose()
    } catch (reason) {
      setError(reason)
      setBusy(false)
    }
  }
  return (
    <Dialog title={title} onClose={onClose}>
      <div className="space-y-3">{children}</div>
      {error !== null && <Problem className="mt-4">{explain(error)}</Problem>}
      <div className="mt-6 flex flex-wrap gap-3">
        <Button variant={variant} disabled={isBusy} onClick={confirm}>
          {action}
        </Button>
        <Button onClick={onClose}>Cancel</Button>
      </div>
    </Dialog>
  )
}
