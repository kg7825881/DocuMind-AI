import { createContext, type ReactNode, useCallback, useContext, useEffect, useState } from 'react'

const ToastContext = createContext<(message: string) => void>(() => undefined)

/** Confirms something briefly, such as "Saved". Never for errors, which must not vanish. */
// oxlint-disable-next-line react/only-export-components
export function useToast() {
  return useContext(ToastContext)
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<{ message: string; id: number } | null>(null)
  const show = useCallback((message: string) => setToast({ message, id: Date.now() }), [])
  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 5000)
    return () => clearTimeout(timer)
  }, [toast])
  return (
    <ToastContext value={show}>
      {children}
      {/* Always present, because screen readers only announce changes inside it. */}
      <div role="status" className="pointer-events-none fixed inset-x-0 bottom-6 z-50 px-4 text-center">
        {toast && (
          <span key={toast.id} className="inline-block rounded-md bg-ink px-4 py-2 text-paper">
            {toast.message}
          </span>
        )}
      </div>
    </ToastContext>
  )
}
