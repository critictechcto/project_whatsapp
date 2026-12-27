import { useEffect, useState } from 'react'

export function formatFileSize(bytes: number): string {
  const MB = 1024 * 1024
  if (bytes >= MB) return `${(bytes / MB).toFixed(bytes % MB ? 1 : 0)} MB`
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`
  return `${bytes} B`
}

/** An object URL for an image file (for a local preview), revoked when the file changes or on unmount. */
export function useObjectUrl(file: File | null | undefined): string | null {
  const [entry, setEntry] = useState<{ file: File; url: string } | null>(null)
  useEffect(() => {
    if (!file || !file.type.startsWith('image/') || typeof URL.createObjectURL !== 'function') return
    const url = URL.createObjectURL(file)
    // The URL must be created and revoked by the same effect, so it is stored from here.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setEntry({ file, url })
    return () => URL.revokeObjectURL(url)
  }, [file])
  return entry && entry.file === file ? entry.url : null
}
