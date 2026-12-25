// Guide: common setup problems. Its questions and answers live in ../setupProblems.ts, which seo.ts
// also writes as FAQ structured data: the visible text and the structured data are the same strings.
import { site } from '../../../config/site'
import { GuideLink, GuideSection, Problem, TextLink } from '../components/prose'
import { guideBySlug } from '../registry'
import { setupProblemGroups } from '../setupProblems'

export default function SetupProblems() {
  return (
    <>
      {setupProblemGroups.map((group) => (
        <GuideSection key={group.id} id={group.id}>
          {group.items.map((item) => (
            <Problem key={item.question} title={item.question}>
              <p>{item.answer}</p>
              {item.guide && (
                <p>
                  Full steps:{' '}
                  <GuideLink slug={item.guide.slug} hash={item.guide.hash}>
                    {guideBySlug(item.guide.slug)?.title}
                  </GuideLink>
                </p>
              )}
            </Problem>
          ))}
        </GuideSection>
      ))}

      <GuideSection id="next">
        <p>
          Tell us what you see, and we help you through it: write to{' '}
          <TextLink href={`mailto:${site.email.support}`}>{site.email.support}</TextLink>, or see the contact options
          below. Starting from the beginning? See <GuideLink slug="how-setup-works" />.
        </p>
      </GuideSection>
    </>
  )
}
