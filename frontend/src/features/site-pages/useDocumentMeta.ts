import { useEffect } from 'react'
import { site } from '../../config/site'

/**
 * Sets the title, description, robots and canonical tags while the page is mounted. Prerendered pages
 * (the pricing calculator) already carry their canonical link and og:url: those are updated in place
 * rather than duplicated.
 */
export function useDocumentMeta(title: string, description: string, noindex: boolean, canonicalPath?: string) {
  useEffect(() => {
    const previousTitle = document.title
    document.title = title

    let descriptionTag = document.querySelector<HTMLMetaElement>('meta[name="description"]')
    const previousDescription = descriptionTag?.content
    const createdDescription = !descriptionTag
    if (!descriptionTag) {
      descriptionTag = document.createElement('meta')
      descriptionTag.name = 'description'
      document.head.appendChild(descriptionTag)
    }
    descriptionTag.content = description

    let robots: HTMLMetaElement | null = null
    if (noindex) {
      robots = document.createElement('meta')
      robots.name = 'robots'
      robots.content = 'noindex'
      document.head.appendChild(robots)
    }

    // The shell has neither tag (scripts/prerender.mjs adds them to the prerendered pages only).
    const added: HTMLElement[] = []
    const restore: Array<() => void> = []
    if (canonicalPath !== undefined) {
      const url = `https://${site.domain}/${canonicalPath}`
      const canonical = document.querySelector<HTMLLinkElement>('link[rel="canonical"]')
      if (canonical) {
        const previous = canonical.href
        canonical.href = url
        restore.push(() => (canonical.href = previous))
      } else {
        const link = document.createElement('link')
        link.rel = 'canonical'
        link.href = url
        added.push(link)
      }
      const ogUrl = document.querySelector<HTMLMetaElement>('meta[property="og:url"]')
      if (ogUrl) {
        const previous = ogUrl.content
        ogUrl.content = url
        restore.push(() => (ogUrl.content = previous))
      } else {
        const meta = document.createElement('meta')
        meta.setAttribute('property', 'og:url')
        meta.content = url
        added.push(meta)
      }
    }
    document.head.append(...added)

    return () => {
      document.title = previousTitle
      for (const element of added) element.remove()
      for (const undo of restore) undo()
      if (createdDescription) descriptionTag.remove()
      else descriptionTag.content = previousDescription ?? ''
      robots?.remove()
    }
  }, [title, description, noindex, canonicalPath])
}
