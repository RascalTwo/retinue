import { useEffect, useState } from 'react'
import { CatalogScreen } from './Catalog.tsx'
import { PeopleScreen } from './People.tsx'
import { Recordings } from './Recordings.tsx'
import { ReviewScreen } from './Review.tsx'
import { refresh } from './reviewStore.ts'
import { SessionBar } from './Session.tsx'
import { useRoute } from './route.ts'
import { Search } from './Search.tsx'
import { StatusScreen } from './Status.tsx'
import { TranscriptScreen } from './Transcript.tsx'

const SCREENS = [
  { hash: '#/status', label: 'Status' },
  { hash: '#/recordings', label: 'Recordings' },
  { hash: '#/search', label: 'Search' },
  { hash: '#/review', label: 'Review' },
  { hash: '#/people', label: 'People' },
  { hash: '#/catalog', label: 'Catalog' },
] as const

export function App() {
  const { path, params } = useRoute()
  useEffect(() => { void refresh() }, [])
  // The nav folds away to give the screen its width (Review's video wants it); remembered.
  const [folded, setFolded] = useState(() => localStorage.getItem('steno.nav') === 'folded')
  const fold = () => setFolded(f => { localStorage.setItem('steno.nav', f ? 'open' : 'folded'); return !f })
  // A transcript is reached from Recordings or Search; Recordings stays lit for it.
  const screen = SCREENS.find(s => s.hash === path) ??
    (path === '#/transcript' ? SCREENS[1] : SCREENS[0])
  const body = path === '#/transcript' ? <TranscriptScreen params={params} />
    : screen.hash === '#/review' ? <ReviewScreen />
    : screen.hash === '#/people' ? <PeopleScreen />
    : screen.hash === '#/catalog' ? <CatalogScreen />
    : screen.hash === '#/recordings' ? <Recordings params={params} />
    : screen.hash === '#/search' ? <Search params={params} />
    : <StatusScreen />
  return (
    <div className={folded ? 'shell folded' : 'shell'}>
      <nav className="sidebar" aria-label="Screens">
        <button type="button" className="fold" data-fold aria-expanded={!folded}
                aria-label={folded ? 'Show the menu' : 'Hide the menu'} title={folded ? 'Show the menu' : 'Hide the menu'}
                onClick={fold}>{folded ? '»' : '«'}</button>
        {!folded && <div className="wordmark">steno</div>}
        <ul hidden={folded}>
          {SCREENS.map(s => (
            <li key={s.hash}>
              <a href={s.hash} aria-current={s === screen ? 'page' : undefined}>{s.label}</a>
            </li>
          ))}
        </ul>
      </nav>
      <main className="screen"><SessionBar />{body}</main>
    </div>
  )
}
