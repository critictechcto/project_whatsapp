import { Plus } from 'lucide-react'
import { useState } from 'react'
import { Button } from '../../../components/app'
import { CreateKeyDialog } from './components/CreateKeyDialog'
import { DailyLimitCard } from './components/DailyLimitCard'
import { DeveloperFrame } from './components/DeveloperFrame'
import { API_GUIDE_PAGES } from './components/guidePages'
import { KeyList } from './components/KeyList'
import { QuickStart } from './components/QuickStart'
import { HelpLink } from '../help/HelpLink'

export function DeveloperKeysPage() {
  const [creating, setCreating] = useState(false)
  const create = () => setCreating(true)
  return (
    <DeveloperFrame
      actions={
        <Button icon={<Plus className="size-4" aria-hidden="true" />} onClick={create}>
          Create key
        </Button>
      }
    >
      <section aria-labelledby="api-keys-heading" className="flex flex-col gap-3">
        <div>
          <h2 id="api-keys-heading" className="font-display text-base font-semibold tracking-[-0.01em] text-ink">
            Keys
          </h2>
          <p className="mt-1 text-[13px] text-muted">
            Several keys can work at once: to replace one, create a new key, update your website, then cancel the old key.{' '}
            <HelpLink slug={API_GUIDE_PAGES.createKey}>How to create and replace a key</HelpLink>
          </p>
        </div>
        <KeyList onCreate={create} />
      </section>
      <DailyLimitCard />
      <QuickStart />
      <CreateKeyDialog open={creating} onOpenChange={setCreating} />
    </DeveloperFrame>
  )
}
