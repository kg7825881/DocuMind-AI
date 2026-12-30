import { useState } from 'react'
import { Button } from './Button.tsx'
import { TextField } from './Field.tsx'

/** A one-time link, to be passed on by hand. */
export function CopyLink({ label, link }: { label: string; link: string }) {
  const [wasCopied, setCopied] = useState(false)
  return (
    <div className="flex items-end gap-3">
      <TextField
        label={label}
        value={link}
        readOnly
        className="min-w-0 grow"
        onFocus={(event) => event.target.select()}
      />
      <Button
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(link)
            setCopied(true)
          } catch {
            setCopied(false) // not permitted, but the field can still be copied by hand
          }
        }}
      >
        {wasCopied ? 'Copied' : 'Copy'}
      </Button>
    </div>
  )
}
