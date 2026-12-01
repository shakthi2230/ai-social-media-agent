import { useCallback, useEffect, useRef, useState } from 'react'
import { NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { Activity, ArrowRight, ArrowUpRight, Check, CheckCircle2, ChevronDown, CircleHelp, Command, Compass, ExternalLink, FileText, Globe2, ImagePlus, Instagram, LoaderCircle, Menu, Moon, PenLine, Plus, Search, Send, Settings, Sparkles, Sun, Target, TrendingUp, X, XCircle, Zap } from 'lucide-react'
import Gallery from './Gallery'
import PostTime from './PostTime'
import { api, assetUrl } from './api'
import { useDailyBatch } from './hooks/useDailyBatch'

const links = [
  { to: '/', label: 'Images', icon: ImagePlus }, { to: '/studio', label: 'Post studio', icon: FileText }, { to: '/published', label: 'History', icon: Instagram },
  { to: '/company', label: 'Company profile', icon: Target }, { to: '/research', label: 'Research', icon: Compass },
  { to: '/settings', label: 'Settings', icon: Settings },
]
const initials = name => (name || 'A').split(/\s+/).map(s => s[0]).join('').slice(0, 2).toUpperCase()
const parsePrompt = raw => { try { const x = JSON.parse(raw); return typeof x === 'object' && x ? x : {} } catch { return {} } }

function Status({ value }) {
  const label = { draft: 'Draft', image_ready: 'Ready for review', approved: 'Approved', published: 'Published', failed: 'Failed', archived: 'Not published' }[value] || value || 'Draft'
  return <span className={`status status-${value || 'draft'}`}><i />{label}</span>
}
function Empty({ icon: Icon = Sparkles, title, text, action }) { return <div className="empty"><div className="empty-icon"><Icon size={22}/></div><h3>{title}</h3><p>{text}</p>{action}</div> }
function GenerateActions({ onGenerate, busy, disabled }) { return <div className="generate-actions"><button className="button button-primary" onClick={()=>onGenerate(false)} disabled={disabled}><Sparkles size={16}/>{busy==='generate'?'Generating…':'Generate 5 posts'}</button><button className="button button-quiet" onClick={()=>onGenerate(true)} disabled={disabled}>Generate without logo</button></div> }

export default function App() {
  const [companies, setCompanies] = useState([]), [companyId, setCompanyId] = useState(''), [company, setCompany] = useState(null)
  const [posts, setPosts] = useState([]), [research, setResearch] = useState([]), [queries, setQueries] = useState([]), [researchLoaded, setResearchLoaded] = useState(false)
  const [busy, setBusy] = useState(''), [error, setError] = useState(''), [toast, setToast] = useState(''), [health, setHealth] = useState('checking')
  const [publishing, setPublishing] = useState(() => localStorage.getItem('publishing-enabled') === 'true')
  const [theme, setTheme] = useState(() => localStorage.getItem('theme') || 'light')
  const [dailyEnabled, setDailyEnabled] = useState(() => localStorage.getItem('prepare-daily') !== 'false')
  const [mobileOpen, setMobileOpen] = useState(false), [modal, setModal] = useState(null), [loading, setLoading] = useState(true), [companiesLoaded, setCompaniesLoaded] = useState(false)
  const location = useLocation()
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('theme', theme) }, [theme])
  useEffect(() => { localStorage.setItem('publishing-enabled', String(publishing)) }, [publishing])
  const refresh = useCallback(async (id, { quiet = false } = {}) => {
    if (!id) return
    if (!quiet) setError('')
    try {
      const [c, p] = await Promise.all([api.company(id), api.posts(id)])
      setCompany(c); setPosts(p.posts || [])

    }
    catch (e) { if (!quiet) setError(e.message) }
  }, [])
  const onDailyReady = useCallback(() => { if (companyId) void refresh(companyId, { quiet: true }) }, [companyId, refresh])
  const daily = useDailyBatch(companyId, dailyEnabled, onDailyReady)
  useEffect(() => { localStorage.setItem('prepare-daily', String(dailyEnabled)) }, [dailyEnabled])
  useEffect(() => {
    let active = true
    api.health().then(() => { if (active) setHealth('online') }).catch(() => { if (active) setHealth('offline') })
    api.companies().then(r => {
      if (!active) return
      const list = r.companies || []
      setCompanies(list)
      setCompaniesLoaded(true)
      if (list.length) setCompanyId(String(list[0].id))
      else setLoading(false)
    }).catch(e => {
      if (active) { setError(e.message); setCompaniesLoaded(true); setLoading(false) }
    })
    return () => { active = false }
  }, [])
  useEffect(() => {
    setResearch([]); setQueries([]); setResearchLoaded(false)
    if (companyId) refresh(companyId).finally(() => setLoading(false))
    else { setCompany(null); setPosts([]); if (companiesLoaded) setLoading(false) }
  }, [companyId, companiesLoaded, refresh])
  useEffect(() => { setMobileOpen(false); window.scrollTo(0, 0) }, [location.pathname])
  useEffect(() => { if (!toast) return; const t = setTimeout(() => setToast(''), 3600); return () => clearTimeout(t) }, [toast])
  const run = async (key, work, success, after = true) => { setBusy(key); setError(''); try { const result = await work(); if (success) setToast(success); if (after && companyId) await refresh(companyId); return result } catch (e) { setError(e.message); if (after && companyId) await refresh(companyId, { quiet: true }); return null } finally { setBusy('') } }
  const generate = (withoutLogo = false) => withoutLogo ? run('generate', () => api.generate(companyId, true), 'Five posts generated without the company logo.') : daily.ensure(true)
  const doResearch = async () => { const r = await run('research', () => api.research(companyId), '', false); if (r) { setResearch(r.research_results || []); setQueries(r.queries || []); setResearchLoaded(true); setToast(`${(r.research_results || []).length} relevant sources found.`) } }
  const actPost = async (post, action) => {
    if (action === 'approve') { await run(`post-${post.id}`, () => api.approve(post.id), 'Post approved.') }
    if (action === 'image') { await run(`post-${post.id}`, () => api.makeImage(post.id), 'Image generated with the company logo.') }
    if (action === 'imageWithoutLogo') { await run(`post-${post.id}`, () => api.makeImage(post.id, true), 'Image generated without the company logo.') }
    if (action === 'publish') {
      if (!publishing) {
        setError('Publishing is off. Turn it on in the top bar before publishing.')
        return
      }
      setError('')
      setModal({ kind: 'publish', post })
    }
    if (action === 'edit') setModal({ kind: 'editPost', post })
    if (action === 'imagePreview') setModal({ kind: 'imagePreview', post })
    if (action === 'preview') setModal({ kind: 'preview', post })
    if (action === 'reuse') await run(`post-${post.id}`, () => api.duplicatePost(post.id), 'New draft created.')
  }
  const confirmPublish = async post => {
    const result = await run(`post-${post.id}`, () => api.publish(post.id), '', false)
    if (!result) return
    setModal(null)
    setToast(result.status === 'dry_run' ? 'Test run, nothing was posted.' : 'Published.')
    if (result.status !== 'dry_run') await refresh(companyId)
  }
  const confirmDeleteCompany = async target => {
    const result = await run('delete', () => api.deleteCompany(target.id), 'Company and associated posts deleted.', false)
    if (!result) return
    const remaining = companies.filter(item => String(item.id) !== String(target.id))
    setCompanies(remaining)
    setCompany(null)
    setPosts([])
    const nextId = remaining.length ? String(remaining[0].id) : ''
    setLoading(Boolean(nextId))
    setCompanyId(nextId)
    setModal(null)
  }
  const cancelConfirmation = () => { setError(''); setModal(null) }
  const savePost = async (post, body) => { const r = await run(`post-${post.id}`, () => api.updatePost(post.id, body), 'Changes saved.'); if (r) setModal(null) }
  const saveCompany = async values => { const r = await run('company', () => api.updateCompany(companyId, values), 'Company profile updated.'); if (r) setModal(null) }
  const createCompany = async url => { const r = await run('analyze', () => api.analyze(url), 'Company analyzed and saved.', false); if (r) { const c = await api.companies(); setCompanies(c.companies || []); const newest = c.companies?.at(-1); if (newest) setCompanyId(String(newest.id)); setModal(null) } }
  const pageProps = { company, companies, companyId, posts, allPosts: posts, research, queries, researchLoaded, busy, error, toast, loading, setError, setModal, run, generate, doResearch, actPost, saveCompany, createCompany, setCompanyId, daily, dailyEnabled, setDailyEnabled }
  const stickyHeading = !['/', '/studio'].includes(location.pathname)
  const companyName = company?.company_name || 'Select a company'
  return <div className="shell">
    <aside className={`sidebar ${mobileOpen ? 'sidebar-open' : ''}`} aria-label="Workspace">
      <button className="icon-button sidebar-close" aria-label="Close menu" onClick={() => setMobileOpen(false)}><X size={18}/></button>
      <NavLink to="/" end className="sidebar-logo" aria-label="BrandPilot AI home" onClick={() => setMobileOpen(false)}>
        <img src={`${import.meta.env.BASE_URL}brandpilot-favicon.png`} alt="" width="32" height="32"/>
        <span>BrandPilot <b>AI</b></span>
      </NavLink>
      <nav className="side-nav" aria-label="Primary navigation">
        {links.map(({ to, label, icon: Icon }) => <NavLink key={to} to={to} end={to === '/'} onClick={() => setMobileOpen(false)} className={({ isActive }) => `nav-link ${isActive ? 'nav-active' : ''}`}>
          <Icon size={17}/><span>{label}</span>
        </NavLink>)}
      </nav>
      <div className="sidebar-bottom">
        <button className="button button-primary add-company" onClick={() => { setMobileOpen(false); setModal({ kind: 'addCompany' }) }}><Plus size={16}/>Add company</button>
        <div className="plan-card">
          <span className="plan-icon"><Zap size={18}/></span>
          <strong>Daily preparation</strong>
          <span>{dailyEnabled ? 'A fresh batch each day' : 'Manual generation enabled'}</span>
          <NavLink to="/settings" className="plan-link">Manage schedule <ArrowRight size={13}/></NavLink>
        </div>
      </div>
    </aside>
    {mobileOpen && <button className="mobile-scrim" aria-label="Close menu" onClick={() => setMobileOpen(false)}/>}
    <main className={`main-area ${stickyHeading ? 'sticky-heading-layout' : ''}`}>
      <header className="topbar">
        <div className="top-left">
          <button className="icon-button mobile-menu" aria-label="Open menu" aria-expanded={mobileOpen} onClick={() => setMobileOpen(true)}><Menu size={20}/></button>
          <nav className="top-links" aria-label="Shortcuts"><NavLink to="/studio">Studio</NavLink><NavLink to="/research">Research</NavLink></nav>
        </div>
        <div className="top-actions">
          <button className="publishing-switch" role="switch" aria-label="Publishing" aria-checked={publishing} onClick={() => setPublishing(v => !v)}><Send size={14}/><span>Publishing {publishing ? 'on' : 'off'}</span></button>
          <button className="theme-switch" aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'} onClick={() => setTheme(value => value === 'dark' ? 'light' : 'dark')}><Moon size={14}/><Sun size={14}/></button>
          <div className="company-select-wrap">
            <span className="company-picker-copy"><strong>{companyName}</strong><span className={`connection ${health}`}><i/>{health === 'online' ? 'API connected' : health === 'offline' ? 'API offline' : 'Checking API'}</span></span>
            <span className="company-avatar">{company?.logo_url ? <img src={assetUrl(company.logo_url)} alt=""/> : initials(company?.company_name)}</span>
            <ChevronDown size={13}/>
            <select aria-label="Select company" value={companyId} onChange={e => setCompanyId(e.target.value)}><option value="">Select a company</option>{companies.map(c => <option key={c.id} value={c.id}>{c.company_name || 'Unnamed company'}</option>)}</select>
          </div>
        </div>
      </header>
      {error && <div className="alert" role="alert"><XCircle size={17}/><span>{error}</span><button aria-label="Dismiss error" onClick={() => setError('')}><X size={15}/></button></div>}
      <div className="page-wrap"><div className="route-content" key={location.pathname}>{loading ? <div className="loading-state"><LoaderCircle size={21}/><span>Loading your workspace…</span></div> : <Routes>
        <Route path="/" element={<Gallery {...pageProps}/>}/>
        <Route path="/studio" element={<StudioPage {...pageProps}/>}/>
        <Route path="/company" element={<CompanyPage {...pageProps}/>}/>
        <Route path="/research" element={<ResearchPage {...pageProps}/>}/>
        <Route path="/published" element={<PublishedPage {...pageProps}/>}/>
        <Route path="/settings" element={<SettingsPage {...pageProps} health={health}/>}/>
      </Routes>}</div></div>
    </main>
    <nav className="mobile-tabs" aria-label="Mobile navigation">
      {links.filter(link => ['/', '/studio', '/published', '/settings'].includes(link.to)).map(({ to, label, icon: Icon }) => <NavLink to={to} key={to} end={to === '/'}><Icon size={19}/>{to === '/studio' ? 'Studio' : label}</NavLink>)}
    </nav>
    {toast && <div className="toast"><CheckCircle2 size={17}/>{toast}</div>}
    {modal?.kind === 'publish' && <PublishDialog post={modal.post} account={company?.instagram_username}
      busy={busy === `post-${modal.post.id}`} error={error} onCancel={cancelConfirmation} onConfirm={confirmPublish}/>}
    {modal?.kind === 'deleteCompany' && <ConfirmationDialog
      title="Delete company?" description={`${modal.company.company_name || 'This company'} and all its posts will be permanently deleted.`}
      icon={XCircle} destructive label="Delete company" pendingLabel="Deleting company…" busy={busy === 'delete'} error={error}
      onCancel={cancelConfirmation} onConfirm={() => confirmDeleteCompany(modal.company)}/>}
    {modal && !['publish', 'deleteCompany'].includes(modal.kind) && <Modal modal={modal} close={()=>setModal(null)} company={company} busy={busy} saveCompany={saveCompany} createCompany={createCompany} savePost={savePost}/>}
  </div>
}

function PageHeading({ title, description, action }) {
  return <div className="page-heading"><div><h1>{title}</h1><p>{description}</p></div>{action}</div>
}

function PostCard({post,actPost,busy}) {
  const image = assetUrl(post.image_url), prompt=parsePrompt(post.image_prompt), tags=(post.hashtags||[]).slice(0,4)
  const logoWarning = post.logo_waived ? 'Company logo omitted by request' : image && !post.logo_applied ? 'Company logo missing' : ''
  return <article className="post-card">
    <div className="image-top"><span className="platform-pill"><Instagram size={13}/>Instagram</span><Status value={post.status}/></div>
    <div className="post-image">
      {image ? <button className="post-image-open" aria-label={`View image for ${post.concept}`} onClick={() => actPost(post, 'imagePreview')}><img src={image} alt={post.concept} loading="lazy"/></button> : <div className="image-placeholder"><ImagePlus size={26}/><span>{post.status === 'draft' ? 'Image pending' : 'No image attached'}</span></div>}
    </div>
    <div className="post-body"><h3 className="post-concept">{prompt.headline || post.concept}</h3><p className="post-caption">{post.caption || 'No caption yet.'}</p>
      <div className="post-logo-note">{logoWarning}</div>
      <div className="hashtags">{tags.length?tags.map((t,i)=><span key={i}>#{String(t).replace(/^#/,'')}</span>):<span className="muted">No hashtags</span>}</div>
      <div className="post-actions"><button className="button button-quiet" onClick={()=>actPost(post,'preview')}>Preview</button><button className="button button-quiet" onClick={()=>actPost(post,'edit')} disabled={post.status==='published'}><PenLine size={14}/>Edit</button>
        {post.status==='draft'&&<><button className="button button-outline" onClick={()=>actPost(post,'image')} disabled={!!busy}><ImagePlus size={14}/>{busy?'Working…':'Generate image'}</button><button className="button button-quiet" onClick={()=>actPost(post,'imageWithoutLogo')} disabled={!!busy}>Generate without logo</button></>}
        {post.status==='image_ready'&&<button className="button button-outline" onClick={()=>actPost(post,'image')} disabled={!!busy}><ImagePlus size={14}/>{busy?'Working…':'Regenerate image'}</button>}
        {post.status==='image_ready'&&!post.logo_applied&&!post.logo_waived&&<button className="button button-quiet" onClick={()=>actPost(post,'imageWithoutLogo')} disabled={!!busy}>Generate without logo</button>}
        {post.status==='image_ready'&&(post.logo_applied||post.logo_waived)&&<button className="button button-approve" onClick={()=>actPost(post,'approve')} disabled={!!busy}><Check size={15}/>Approve</button>}
        {['approved','failed'].includes(post.status)&&<button className="button button-outline" onClick={()=>actPost(post,'publish')} disabled={!!busy}><Send size={14}/>{post.status==='failed'?'Retry publish':'Publish'}</button>}
        {post.status==='published'&&<><span className="published-note"><CheckCircle2 size={14}/> Published</span><button className="button button-quiet" onClick={()=>actPost(post,'reuse')}>Reuse as new draft</button></>}
      </div><div className="card-footer">
        {post.status === 'published' ? post.published_at ? <>Published <PostTime value={post.published_at}/></> : 'Publish time unavailable' :
          post.created_at && <>Created <PostTime value={post.created_at}/></>}
      </div>
    </div>
  </article>
}
function StudioPage(p) {
  const posts = p.posts.filter(post => !['published', 'archived'].includes(post.status)).slice(0, 5)
  const inProgress = p.daily.state === 'running' || (p.companyId && p.daily.enabled && p.daily.state === 'idle')
  const failed = ['failed', 'unsupported'].includes(p.daily.state)
  return <>
    <PageHeading title="Post studio" description="Create, review and publish Instagram content for your brand." action={<GenerateActions onGenerate={p.generate} busy={p.busy} disabled={!p.companyId || !!p.busy || inProgress}/>}/>
    {(inProgress || failed) && <section className={`panel daily-progress ${failed ? 'daily-error' : ''}`} role={failed ? 'alert' : 'status'}>
      <span className="banner-icon">{failed ? <XCircle size={20}/> : <LoaderCircle size={20}/>}</span>
      <div><h2>{failed ? "Today's posts could not be prepared" : "Preparing today's posts"}</h2>
        <p>{failed ? p.daily.error : 'Researching your brand, writing five posts and creating their visuals.'}</p>
        {inProgress && p.daily.elapsed_seconds != null && <small>Elapsed {Math.floor(p.daily.elapsed_seconds / 60)}m {p.daily.elapsed_seconds % 60}s</small>}
      </div>
      {failed && <button className="button button-primary" onClick={() => p.daily.ensure(true)}>Try again</button>}
    </section>}
    {posts.length ? <section className="post-grid" aria-label="Post studio cards">{posts.map(post => <PostCard key={post.id} post={post} {...p}/>)}</section> :
      !inProgress && !failed && <Empty icon={ImagePlus} title={p.company ? 'Your studio is ready' : 'Add a company to get started'}
        text={p.company ? 'Generate a batch to see your drafts and visuals here.' : 'Add a website to build your brand profile and generate posts.'}
        action={!p.company && <button className="button button-primary" onClick={() => p.setModal({ kind: 'addCompany' })}><Plus size={15}/>Add company</button>}/>}
  </>
}
function CompanyLogoActions({ company, busy, run }) {
  return <div className="company-logo-actions">
    <button className="button button-outline" onClick={() => run('logo', () => api.extractLogo(company.id))} disabled={!!busy}>{busy === 'logo' ? 'Searching…' : 'Find official logo'}</button>
    <label className={`button button-outline logo-upload ${busy ? 'is-disabled' : ''}`}>
      Upload logo
      <input type="file" aria-label="Upload company logo" accept=".png,.jpg,.jpeg,.svg,.webp" disabled={!!busy} onChange={event => {
        const file = event.target.files?.[0]
        event.target.value = ''
        if (file) void run('logo-upload', () => api.uploadLogo(company.id, file), 'Company logo saved.')
      }}/>
    </label>
  </div>
}

function CompanyPage(p) {
  const c=p.company
  const logoMessage=c?.logo_url?'Logo ready · automatically added to generated images':c?.logo_status==='extracting'?'Finding the original website logo…':c?.logo_error||'The website logo will be fetched automatically when you generate posts.'
  return <><PageHeading title="Company profile" description="Manage the brand details that guide your posts." action={c&&<button className="button button-outline" onClick={()=>p.setModal({kind:'editCompany'})}><PenLine size={15}/>Edit profile</button>}/>{c?<><div className="profile-hero">{c.logo_url?<img className="profile-logo-img" src={assetUrl(c.logo_url)} alt={`${c.company_name} original logo`}/>:<div className="profile-logo-missing">{initials(c.company_name)}</div>}<div className="profile-title"><h2>{c.company_name || 'Your company'}</h2><a href={c.website_url} target="_blank" rel="noreferrer">{c.website_url} <ExternalLink size={13}/></a><small className={`brand-logo-status ${c.logo_url?'ready':''}`}>{logoMessage}</small><CompanyLogoActions company={c} busy={p.busy} run={p.run}/></div><span className="profile-industry">{c.industry || 'Industry not set'}</span></div>
    <div className="profile-grid"><section className="panel profile-overview"><div className="section-heading"><div><h2>Brand overview</h2></div><span className="pulse-mark"><Target size={15}/></span></div><p className="overview-text">{c.overview || 'Add an overview to help shape relevant, on-brand content.'}</p><div className="profile-facts"><div><span>Brand tone</span><b>{c.brand_tone || 'Not defined'}</b></div><div><span>Audience</span><b>{(c.target_audience||[]).length ? c.target_audience.join(', ') : 'Not defined'}</b></div></div></section><TagPanel title="Services" items={c.services} icon={Zap}/><TagPanel title="Products & solutions" items={c.products} icon={ImagePlus}/><TagPanel title="Customer problems" items={c.problems_solved} icon={Target}/><TagPanel title="How the company works" items={c.process} icon={Activity}/><TagPanel title="Content pillars" items={c.content_topics} icon={Compass}/><TagPanel title="Strengths" items={c.strengths} icon={CheckCircle2}/><TagPanel title="Technologies" items={c.technologies} icon={Command}/></div></>:<Empty icon={Target} title="Let’s meet your brand" text="Share your company website to build an editable profile that guides the content engine." action={<button className="button button-primary" onClick={()=>p.setModal({kind:'addCompany'})}><Plus size={15}/>Add a company</button>}/>}</>
}
function TagPanel({title,items=[],icon:Icon}) { return <section className="panel tag-panel"><div className="section-heading"><div><h2>{title}</h2><p>{items?.length||0} {items?.length===1?'detail':'details'}</p></div><span className="pulse-mark"><Icon size={15}/></span></div><div className="tag-list">{items?.length?items.map((item,i)=><span className="profile-tag" key={i}>{item}</span>):<span className="muted">No details added yet.</span>}</div></section> }
function ResearchPage(p) { return <><PageHeading title="Research & trends" description="Find current stories and trends for your industry." action={<button className="button button-primary" onClick={p.doResearch} disabled={!p.companyId || !!p.busy}><Compass size={16}/>{p.busy==='research'?'Researching…':'Discover trends'}</button>}/><div className="research-banner"><div className="research-banner-icon"><TrendingUp size={20}/></div><div><b>Research sources</b><span>Open a result to read the original story.</span></div><span className="source-count">{p.research.length} {p.research.length===1?'SOURCE':'SOURCES'}</span></div>{p.research.length?<><div className="query-pills">{p.queries.map((q,i)=><span key={i}><Search size={12}/>{q}</span>)}</div><div className="research-grid">{p.research.map((item,i)=><a href={item.url} target="_blank" rel="noreferrer" className="research-card" key={item.url}><div className="research-card-top"><span className={`research-number n-${i%4}`}><Compass size={16}/></span><span className="topic-pill">{item.published_date?'Fresh signal':'Industry insight'}</span><ArrowUpRight size={16}/></div><h3>{item.title || 'Untitled source'}</h3><p>{item.snippet || 'No summary was provided by the source.'}</p><div className="source-meta"><span className="source-favicon">{(item.source_domain||'S')[0].toUpperCase()}</span><b>{item.source_domain || new URL(item.url).hostname}</b><span>{item.published_date || 'Date unavailable'}</span></div></a>)}</div></>:<Empty icon={Compass} title="Find your next good story" text="Discover current articles and insights selected for your company's industry, services and products." action={<button className="button button-primary" onClick={p.doResearch} disabled={!p.companyId || !!p.busy}><Compass size={15}/>{p.busy==='research'?'Searching sources…':'Discover trends'}</button>}/>}</> }
function PublishedPage(p) { const list=p.posts.filter(x=>['published','archived'].includes(x.status)); const liveCount=list.filter(x=>x.status==='published').length; return <><PageHeading title="History" description="Published posts and drafts archived when a new daily batch was prepared."/><div className="archive-summary"><div className="archive-mark"><Instagram size={20}/></div><div><b>{liveCount} published {liveCount===1?'post':'posts'}, {list.length-liveCount} not published</b><span>Archived drafts stay here for reference. Reuse a published post as a new draft when needed.</span></div><span className="archive-total">{String(list.length).padStart(2,'0')} <small>TOTAL</small></span></div>{list.length?<section className="post-grid" aria-label="History cards">{list.map(post=><PostCard key={post.id} post={post} {...p}/>)}</section>:<Empty icon={Instagram} title="Your published work will live here" text="Approved posts appear here once the backend confirms they were published. Publishing may be configured as a dry run." action={<NavLink to="/studio" className="button button-outline">Go to post studio <ArrowRight size={15}/></NavLink>}/>}</> }
function SettingsPage(p) { return <><PageHeading title="Settings" description="Configure your workspace connection and company data."/><div className="settings-grid"><section className="panel settings-panel"><div className="section-heading"><div><h2>API connection</h2><p>FastAPI service status</p></div><span className={`settings-health ${p.health}`}><i/>{p.health}</span></div><div className="settings-row"><div className="settings-icon"><Globe2 size={17}/></div><div><b>Backend API</b><span>Configured through VITE_API_BASE_URL</span></div><span className={`settings-value ${p.health}`}>{p.health==='online'?'Connected':p.health==='offline'?'Unavailable':'Checking'}</span></div><div className="settings-row"><div className="settings-icon"><FileText size={17}/></div><div><b>Data persistence</b><span>Company and post data served by your existing SQLite database</span></div><span className="settings-value">SQLite</span></div><div className="config-note"><CircleHelp size={15}/><span>Set <code>VITE_API_BASE_URL</code> in <code>frontend/.env</code> to point this UI at your API.</span></div></section><section className="panel settings-panel"><div className="section-heading"><div><h2>Workspace company</h2><p>Current company selection</p></div><span className="pulse-mark"><Target size={15}/></span></div>{p.company?<div className="pulse-brand"><span className="company-avatar big">{initials(p.company.company_name)}</span><div><b>{p.company.company_name}</b><span>{p.company.industry || 'Industry not set'}</span></div></div>:<div className="muted">No company selected.</div>}<div className="settings-row company-row"><div className="settings-icon"><Globe2 size={17}/></div><div><b>Switch company</b><span>Select a saved profile in the top bar</span></div><ChevronDown size={16}/></div>{p.company && <button className="danger-button" disabled={!!p.busy} onClick={() => { p.setError(''); p.setModal({ kind: 'deleteCompany', company: p.company }) }}><XCircle size={15}/>Delete current company</button>}</section></div><section className="panel daily-settings"><label><span><b>Prepare fresh posts automatically each day</b><small>Creates a new batch the first time you open the app each local day.</small></span><input type="checkbox" checked={p.dailyEnabled} onChange={e=>p.setDailyEnabled(e.target.checked)}/></label></section></> }

function ConfirmationDialog({ title, description, icon: Icon, destructive = false, label, pendingLabel, busy, error, onCancel, onConfirm, children }) {
  const dialog = useRef(null)
  useEffect(() => {
    const element = dialog.current
    element.showModal()
    return () => element.close()
  }, [])

  return <dialog ref={dialog} className={`modal confirmation-dialog ${destructive ? 'confirmation-danger' : ''}`}
    aria-labelledby="confirmation-title" aria-describedby="confirmation-description" onCancel={event => {
      event.preventDefault()
      if (!busy) onCancel()
    }}>
    <div className="modal-head confirmation-head">
      <span className="confirmation-icon"><Icon size={20}/></span>
      <div>
        <h2 id="confirmation-title">{title}</h2>
        <p id="confirmation-description">{description}</p>
      </div>
    </div>
    {children}
    {error && <div className="confirmation-error" role="alert">{error}</div>}
    <div className="modal-foot">
      <button type="button" className="button button-quiet" autoFocus disabled={busy} onClick={onCancel}>Cancel</button>
      <button type="button" className={`button ${destructive ? 'button-destructive' : 'button-primary'}`} disabled={busy} onClick={onConfirm}>
        {busy && <LoaderCircle size={15}/>}
        {busy ? pendingLabel : label}
      </button>
    </div>
  </dialog>
}

function PublishDialog({ post, account, busy, error, onCancel, onConfirm }) {
  return <ConfirmationDialog title="Confirm Instagram post"
    description={`Publish this image and caption to ${account ? `@${account.replace(/^@/, '')}` : 'your connected account'}?`}
    icon={Instagram} label="Confirm publish" pendingLabel="Publishing…" busy={busy} error={error}
    onCancel={onCancel} onConfirm={() => onConfirm(post)}>
    <div className="publish-preview">
      {post.image_url && <img src={assetUrl(post.image_url)} alt={post.concept}/>}
      <div className="publish-caption">
        <strong>{post.concept}</strong>
        <p>{post.caption}</p>
        {!!post.hashtags?.length && <div className="hashtags">
          {post.hashtags.map((tag, index) => <span key={index}>#{String(tag).replace(/^#/, '')}</span>)}
        </div>}
      </div>
    </div>
  </ConfirmationDialog>
}

function Modal({modal,close,company,busy,saveCompany,createCompany,savePost}) {
 const post=modal.post, spec=post?parsePrompt(post.image_prompt):{}
 const [form,setForm]=useState(()=>modal.kind==='editPost'?{caption:post.caption||'',hashtags:(post.hashtags||[]).map(t=>String(t).replace(/^#/,'')).join(', '),headline:spec.headline||'',subtext:spec.subtext||''}:modal.kind==='editCompany'?{...Object.fromEntries(['company_name','industry','overview','brand_tone'].map(k=>[k,company?.[k]||''])),...withLists(company)}:{website_url:''})
 const change=(k,v)=>setForm(f=>({...f,[k]:v})), submit=e=>{e.preventDefault();if(modal.kind==='editCompany'){const data={...form};for(const k of ['services','products','problems_solved','process','technologies','target_audience','strengths','content_topics'])data[k]=String(data[k]||'').split(',').map(x=>x.trim()).filter(Boolean);saveCompany(data)}else if(modal.kind==='editPost')savePost(post,{caption:form.caption,hashtags:form.hashtags.split(',').map(x=>x.trim()).filter(Boolean),headline:form.headline,subtext:form.subtext});else createCompany(form.website_url.trim())}
 const title={editCompany:'Edit company profile',addCompany:'Add your company',editPost:'Refine this post',preview:post?.concept || 'Post preview',imagePreview:'Generated image'}[modal.kind]
 if(modal.kind==='imagePreview') return <div className="image-lightbox" role="dialog" aria-modal="true" aria-label="Full image preview" onMouseDown={e=>{if(e.target===e.currentTarget)close()}} onKeyDown={e=>{if(e.key==='Escape')close()}} tabIndex={-1}><button className="lightbox-close" aria-label="Close full image" onClick={close}><X size={19}/></button><div className="lightbox-heading"><span>GENERATED VISUAL</span><b>{post.concept}</b></div><img src={assetUrl(post.image_url)} alt={post.concept}/><a className="lightbox-original" href={assetUrl(post.image_url)} target="_blank" rel="noreferrer">Open original image <ExternalLink size={14}/></a></div>
 return <div className="modal-backdrop" onMouseDown={e=>{if(e.target===e.currentTarget)close()}}><div className={`modal ${modal.kind==='preview'?'preview-modal':''}`} role="dialog" aria-modal="true" aria-labelledby="dialog-title"><div className="modal-head"><div><h2 id="dialog-title">{title}</h2></div><button className="icon-button" aria-label="Close dialog" onClick={close}><X size={18}/></button></div>
 {modal.kind==='preview'?<><div className="preview-visual">{post.image_url?<img src={assetUrl(post.image_url)} alt={post.concept}/>:<div className="image-placeholder"><ImagePlus size={24}/><span>No generated image yet</span></div>}<div className="preview-label"><Instagram size={15}/> INSTAGRAM POST</div></div><div className="preview-copy"><div className="preview-concept"><span>CONCEPT</span><b>{spec.headline||post.concept}</b>{spec.subtext&&<small>{spec.subtext}</small>}</div><Status value={post.status}/><p>{post.caption}</p><div className="hashtags">{(post.hashtags||[]).map((t,i)=><span key={i}>#{String(t).replace(/^#/,'')}</span>)}</div></div><div className="modal-foot"><button className="button button-quiet" onClick={close}>Close preview</button></div></>:<form onSubmit={submit}><div className="modal-form">{modal.kind==='addCompany'?<><label>Company website URL<input required type="url" placeholder="https://yourcompany.com" value={form.website_url} onChange={e=>change('website_url',e.target.value)}/><small>We’ll analyze the public site and save the resulting profile.</small></label></>:modal.kind==='editCompany'?<><label>Company name<input value={form.company_name} onChange={e=>change('company_name',e.target.value)}/></label><label>Industry<input value={form.industry} onChange={e=>change('industry',e.target.value)}/></label><label>Overview<textarea rows="4" value={form.overview} onChange={e=>change('overview',e.target.value)}/></label><label>Brand tone<input value={form.brand_tone} onChange={e=>change('brand_tone',e.target.value)}/></label>{['services','products','problems_solved','process','technologies','target_audience','strengths','content_topics'].map(k=><label key={k}>{k.replaceAll('_',' ')}<input value={form[k]||''} onChange={e=>change(k,e.target.value)} placeholder="Comma-separated"/></label>)}</>:<><label>Post concept<input value={form.headline} maxLength="120" onChange={e=>change('headline',e.target.value)}/></label><label>Supporting line<input value={form.subtext} maxLength="160" onChange={e=>change('subtext',e.target.value)}/></label><label>Caption<textarea required rows="5" maxLength="2200" value={form.caption} onChange={e=>change('caption',e.target.value)}/><small>{form.caption.length}/2200</small></label><label>Hashtags<input value={form.hashtags} onChange={e=>change('hashtags',e.target.value)} placeholder="brand, marketing, ideas"/><small>Separate hashtags with commas.</small></label></>}</div><div className="modal-foot"><button type="button" className="button button-quiet" onClick={close}>Cancel</button><button className="button button-primary" disabled={!!busy}>{busy?'Saving…':modal.kind==='addCompany'?'Analyze & save': 'Save changes'}<ArrowRight size={15}/></button></div></form>}</div></div>
}
function withLists(company) { return Object.fromEntries(['services','products','problems_solved','process','technologies','target_audience','strengths','content_topics'].map(k=>[k,(company?.[k]||[]).join(', ')])) }


