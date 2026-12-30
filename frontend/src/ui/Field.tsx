import { type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, useId } from 'react'

const control =
  'min-h-10 w-full rounded-md border border-control bg-paper px-3 py-1.5 text-ink ' +
  'placeholder:text-muted aria-invalid:border-bad'

interface Common {
  label: string
  hint?: ReactNode
}

export function TextField({
  label,
  hint,
  className = '',
  ...props
}: Common & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId()
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block font-semibold">
        {label}
      </label>
      <input
        id={id}
        aria-describedby={hint ? `${id}-hint` : undefined}
        className={control}
        {...props}
      />
      {hint && (
        <p id={`${id}-hint`} className="mt-1 text-[0.95rem] text-muted">
          {hint}
        </p>
      )}
    </div>
  )
}

export function SelectField({
  label,
  hint,
  className = '',
  children,
  ...props
}: Common & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId()
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block font-semibold">
        {label}
      </label>
      <select
        id={id}
        aria-describedby={hint ? `${id}-hint` : undefined}
        className={`${control} pr-9`}
        {...props}
      >
        {children}
      </select>
      {hint && (
        <p id={`${id}-hint`} className="mt-1 text-[0.95rem] text-muted">
          {hint}
        </p>
      )}
    </div>
  )
}
