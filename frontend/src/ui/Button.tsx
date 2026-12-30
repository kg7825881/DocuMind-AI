import type { ButtonHTMLAttributes } from 'react'
import { Link, type LinkProps } from 'react-router'

const base =
  'inline-flex min-h-10 items-center justify-center gap-2 rounded-md py-1.5 ' +
  'disabled:opacity-55 aria-disabled:opacity-55'

const variants = {
  primary: 'px-4 font-semibold bg-action text-on-action hover:opacity-90',
  plain: 'px-4 font-semibold border border-control bg-paper text-ink hover:bg-desk',
  quiet: 'px-2 font-medium text-ink underline decoration-control underline-offset-4 hover:decoration-ink',
  danger: 'px-4 font-semibold border border-bad bg-paper text-bad hover:bg-bad-soft',
}

export type Variant = keyof typeof variants

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
}

export function Button({ variant = 'plain', type = 'button', className = '', ...props }: Props) {
  return <button type={type} className={`${base} ${variants[variant]} ${className}`} {...props} />
}

export function ButtonLink({
  variant = 'plain',
  className = '',
  ...props
}: LinkProps & { variant?: Variant }) {
  return <Link className={`${base} ${variants[variant]} ${className}`} {...props} />
}
