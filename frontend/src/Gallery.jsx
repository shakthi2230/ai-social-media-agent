import { ArrowRight, CircleAlert, Image, LoaderCircle, Zap } from 'lucide-react'
import { assetUrl } from './api'
import PostTime from './PostTime'

export default function Gallery({ companyId, allPosts, daily, busy, actPost, generate, setModal }) {
  const visuals = allPosts.filter(post => post.image_url).sort((a, b) => b.id - a.id).slice(0, 5)
  const running = daily.state === 'running' || Boolean(companyId && daily.enabled && daily.state === 'idle')
  const failed = ['failed', 'unsupported'].includes(daily.state)

  return <div className="gallery">
    <header className="page-heading gallery-heading"><h1>Images</h1></header>
    {visuals.length ? <section className="post-grid" aria-label="Latest generated images">
      {visuals.map(post => <figure className="visual-tile" key={post.id}>
        <button type="button" onClick={() => actPost(post, 'imagePreview')} aria-label={`View image for ${post.concept}`}>
          <img src={assetUrl(post.image_url)} alt={post.concept}/>
        </button>
        <figcaption><PostTime value={post.created_at}/></figcaption>
      </figure>)}
    </section> : <div className="empty gallery-empty">
        <span className="empty-icon"><Image size={22}/></span>
        <h2>No images yet</h2>
    </div>}
    <section className={`batch-ribbon ${failed ? 'batch-failed' : ''}`} aria-live="polite">
      <span className="batch-icon">{running ? <LoaderCircle size={21}/> : failed ? <CircleAlert size={21}/> : <Zap size={21}/>}</span>
      <div>
        <h2>{running ? 'Preparing today’s batch' : failed ? 'Daily batch needs attention' : 'Generate a fresh batch'}</h2>
        <p>{running ? 'Research, captions and visuals are in progress.' : failed ? daily.error : 'Get five branded posts ready to review.'}</p>
      </div>
      <div className="generate-actions">
        <button className="button button-primary" onClick={() => companyId ? generate() : setModal({ kind: 'addCompany' })} disabled={running || !!busy}>
          {companyId ? failed ? 'Try again' : 'Generate posts' : 'Add company'} <ArrowRight size={14}/>
        </button>
        {companyId && <button className="button button-outline" onClick={() => generate(true)} disabled={running || !!busy}>Generate without logo</button>}
      </div>
    </section>
  </div>
}
