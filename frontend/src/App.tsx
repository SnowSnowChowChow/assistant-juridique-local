import {
  BookOpen,
  Clock3,
  FilePlus2,
  Files,
  LogOut,
  Menu,
  MessageSquarePlus,
  Pencil,
  RefreshCw,
  Scale,
  Search,
  Send,
  Settings,
  ShieldCheck,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { matchPath, useLocation, useNavigate } from "react-router-dom";
import { api, Conversation, ConversationDetail, CorpusStats, Job, OfficialSourcesStatus, User, watchJob } from "./api/client";
import { formatFileSize, parseTemplateFields } from "./features/documents";
import { elapsedJobSeconds, utcTimestampMillis } from "./features/jobTime";

type Page = "chat" | "documents" | "watch" | "admin";
type AnalysisMode = "flash" | "fast" | "deep";

function formatResponseTime(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  return `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, "0")} s`;
}

function AuthScreen({ onAuthenticated }: { onAuthenticated: (user: User) => void }) {
  const [setup, setSetup] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<{ setup_required: boolean }>("/auth/setup-status").then((value) => setSetup(value.setup_required));
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const form = new FormData(event.currentTarget);
    try {
      const payload = Object.fromEntries(form.entries());
      const result = await api<{ user: User }>(setup ? "/auth/setup" : "/auth/login", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      onAuthenticated(result.user);
    } catch (reason) {
      setError((reason as Error).message);
    }
  }

  if (setup === null) return <div className="center-card">Initialisation…</div>;
  return (
    <main className="auth-shell">
      <section className="auth-card">
        <div className="brand-mark"><Scale size={26} /></div>
        <p className="eyebrow">ENVIRONNEMENT LOCAL SÉCURISÉ</p>
        <h1>{setup ? "Créer le compte administrateur" : "Assistant juridique"}</h1>
        <p className="muted">Vos documents restent sur la machine serveur.</p>
        <form onSubmit={submit}>
          {setup && <label>Nom affiché<input name="display_name" required autoComplete="name" /></label>}
          <label>Nom d’utilisateur<input name="username" required autoComplete="username" /></label>
          <label>Mot de passe<input name="password" type="password" required minLength={12} autoComplete={setup ? "new-password" : "current-password"} /></label>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="primary" type="submit">{setup ? "Initialiser" : "Se connecter"}</button>
        </form>
      </section>
    </main>
  );
}

function SourcePanel({ sources }: { sources: ConversationDetail["messages"][number]["sources"] }) {
  if (!sources.length) return null;
  return (
    <details className="sources">
      <summary><BookOpen size={15} /> {sources.length} source{sources.length > 1 ? "s" : ""}</summary>
      <div className="source-list">
        {sources.map((source) => (
          <article key={source.key}>
            <span className="source-key">{source.key}</span>
            <div><strong>{source.title}</strong><p>{source.excerpt}</p>{source.source_url && <a href={source.source_url} target="_blank" rel="noreferrer">Ouvrir la source officielle</a>}</div>
          </article>
        ))}
      </div>
    </details>
  );
}

function ChatPage({ activeId, refresh, onRename, onDelete }: { activeId: string | null; refresh: () => Promise<void>; onRename: () => Promise<void>; onDelete: () => Promise<void> }) {
  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [attachments, setAttachments] = useState<Array<{ id: string; filename: string }>>([]);
  const [progress, setProgress] = useState(0);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [error, setError] = useState("");
  const [analysisMode, setAnalysisMode] = useState<AnalysisMode>("fast");
  const [runtimeMode, setRuntimeMode] = useState({ answer_mode: "unknown", llm_model: "", llm_flash_model: "" });
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const watchStopRef = useRef<(() => void) | null>(null);
  const jobCreatedAtRef = useRef<string | null>(null);
  useEffect(() => {
    void api<typeof runtimeMode>("/health/ready").then(setRuntimeMode).catch(() => undefined);
  }, []);

  const load = useCallback(async () => {
    if (!activeId) return setDetail(null);
    setDetail(await api<ConversationDetail>(`/conversations/${activeId}`));
  }, [activeId]);
  const stopTracking = useCallback(() => {
    watchStopRef.current?.();
    watchStopRef.current = null;
  }, []);
  const trackJob = useCallback((job: Job) => {
    stopTracking();
    setActiveJobId(job.id); setBusy(true); setProgress(job.progress);
    jobCreatedAtRef.current = job.created_at ?? null;
    setElapsedSeconds(elapsedJobSeconds(job.created_at));
    watchStopRef.current = watchJob(job.id, (update) => {
      setProgress(update.progress);
      if (update.status === "complete") {
        stopTracking(); setBusy(false); setActiveJobId(null); void load(); void refresh();
      }
      if (update.status === "failed") {
        stopTracking(); setBusy(false); setActiveJobId(null); setError(update.error ?? "La génération a échoué.");
      }
      if (update.status === "cancelled") {
        stopTracking(); setBusy(false); setActiveJobId(null); setError("Génération interrompue.");
      }
    });
  }, [load, refresh, stopTracking]);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => { setAttachments([]); setAnalysisMode("fast"); }, [activeId]);
  useEffect(() => {
    let cancelled = false;
    stopTracking();
    setBusy(false); setActiveJobId(null); setProgress(0);
    if (!activeId) return;
    void api<Job | null>(`/conversations/${activeId}/active-job`).then((job) => {
      if (!cancelled && job && ["queued", "running"].includes(job.status)) trackJob(job);
    }).catch(() => undefined);
    return () => { cancelled = true; stopTracking(); };
  }, [activeId, stopTracking, trackJob]);
  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [detail, busy]);
  useEffect(() => {
    if (!busy) { setElapsedSeconds(0); return; }
    const timer = window.setInterval(() => setElapsedSeconds(elapsedJobSeconds(jobCreatedAtRef.current)), 1000);
    return () => window.clearInterval(timer);
  }, [busy]);

  async function attach(file: File | undefined) {
    if (!file || !activeId) return;
    setUploading(true); setError("");
    const data = new FormData();
    data.set("file", file);
    data.set("conversation_id", activeId);
    data.set("category", "temporary");
    try {
      const uploaded = await api<{ id: string; filename: string }>("/documents", { method: "POST", body: data });
      setAttachments((current) => [...current, uploaded]);
    } catch (reason) { setError((reason as Error).message); }
    finally { setUploading(false); if (fileRef.current) fileRef.current.value = ""; }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    if (!activeId || !question.trim() || busy) return;
    jobCreatedAtRef.current = null;
    setElapsedSeconds(0); setError(""); setBusy(true); setProgress(0);
    try {
      const job = await api<Job>(`/conversations/${activeId}/messages`, {
        method: "POST",
        body: JSON.stringify({ content: question, attachment_ids: attachments.map((item) => item.id), analysis_mode: analysisMode }),
      });
      trackJob(job);
      setQuestion(""); setAttachments([]); await load(); await refresh();
    } catch (reason) { setBusy(false); setError((reason as Error).message); }
  }

  async function cancelGeneration() {
    if (!activeJobId) return;
    try {
      await api<Job>(`/jobs/${activeJobId}/cancel`, { method: "POST" });
      stopTracking();
      setBusy(false);
      setActiveJobId(null);
      setError("Génération interrompue.");
    } catch (reason) { setError((reason as Error).message); }
  }

  if (!activeId) return <section className="empty"><Scale size={40} /><h2>{runtimeMode.answer_mode === "documentary" ? "Votre recherche documentaire" : "Votre espace de travail"}</h2><p>Sélectionnez ou créez une conversation.</p></section>;
  const progressLabel = runtimeMode.answer_mode === "documentary"
    ? "Recherche et sélection des passages du corpus"
    : progress < 20
    ? "Mise en file et préparation de votre demande"
    : progress < 85
      ? analysisMode === "deep" ? "Recherche des sources et analyse approfondie" : analysisMode === "flash" ? "Recherche des sources et rédaction Flash" : "Recherche des sources et rédaction rapide"
      : "Vérification des citations et préparation de la réponse";
  const elapsedLabel = `${Math.floor(elapsedSeconds / 60)} min ${String(elapsedSeconds % 60).padStart(2, "0")} s`;
  return (
    <section className="chat-page">
      <header className="page-header"><div><p className="eyebrow">DOSSIER DE TRAVAIL</p><h2>{detail?.title ?? "Conversation"}</h2></div><div className="header-actions"><button className="quiet-button" onClick={() => void onRename()} aria-label="Renommer"><Pencil size={15} /></button><button className="quiet-button danger" onClick={() => void onDelete()} aria-label="Supprimer"><Trash2 size={15} /></button><span className="local-badge"><ShieldCheck size={14} /> Traitement local</span></div></header>
      {runtimeMode.answer_mode === "documentary" && <p className="disclaimer" role="status">Recherche documentaire : les réponses présentent des passages exacts et leurs références. L’analyse juridique et la rédaction automatique restent expérimentales ; utilisez Documents pour remplir le canevas avec un texte vérifié.</p>}
      <div className="messages">
        {detail?.messages.map((message) => (
          <article className={`message ${message.role}`} key={message.id}>
            <div className="avatar">{message.role === "user" ? "Vous" : <Scale size={18} />}</div>
            <div className="message-body">
              {message.role === "assistant" && message.status === "clarification" &&
                <div className="clarification-label">Précision nécessaire avant de conclure</div>}
              {message.role === "assistant" && message.response_seconds !== null && message.response_seconds !== undefined &&
                <div className="response-duration"><Clock3 size={13} /> Réponse en {formatResponseTime(message.response_seconds)}</div>}
              {message.role === "assistant" ? <ReactMarkdown>{message.content}</ReactMarkdown> : <p>{message.content}</p>}
              <SourcePanel sources={message.sources} />
            </div>
          </article>
        ))}
        {busy && <div className="generation-status" role="status" aria-live="polite" aria-label="Analyse juridique en cours">
          <div className="generation-status-heading"><RefreshCw className="spin" size={16} /><span>{progressLabel}</span><strong>{progress}%</strong></div>
          <div className="progress-track" aria-hidden="true"><span style={{ width: `${Math.max(7, progress)}%` }} /></div>
          <small>Temps écoulé : {elapsedLabel} · {runtimeMode.answer_mode === "documentary" ? "Sélection de passages" : analysisMode === "deep" ? "Analyse approfondie" : analysisMode === "flash" ? "Flash" : "Rapide"} · {analysisMode === "flash" ? runtimeMode.llm_flash_model : runtimeMode.llm_model}</small>
          <button type="button" className="cancel-generation" onClick={() => void cancelGeneration()}><X size={14} /> Interrompre</button>
        </div>}
        {error && <p className="error">{error}</p>}<div ref={endRef} />
      </div>
      {attachments.length > 0 && <div className="attachment-chips">{attachments.map((item) => <span key={item.id}>{item.filename}<button type="button" onClick={() => setAttachments((current) => current.filter((candidate) => candidate.id !== item.id))} aria-label={`Retirer ${item.filename}`}><X size={13} /></button></span>)}</div>}
      {runtimeMode.answer_mode === "analysis" && <div className="analysis-mode" role="group" aria-label="Mode d’analyse">
        <button type="button" className={analysisMode === "flash" ? "active" : ""} disabled={busy} onClick={() => setAnalysisMode("flash")}><strong>Flash</strong><span>Réponses courtes et demandes simples</span></button>
        <button type="button" className={analysisMode === "fast" ? "active" : ""} disabled={busy} onClick={() => setAnalysisMode("fast")}><strong>Rapide</strong><span>Questions courantes, résumés et rédaction</span></button>
        <button type="button" className={analysisMode === "deep" ? "active" : ""} disabled={busy} onClick={() => setAnalysisMode("deep")}><strong>Analyse approfondie</strong><span>Dossiers complexes et comparaisons juridiques</span></button>
      </div>}
      <form className="composer" onSubmit={send}>
        <input ref={fileRef} className="file-input" type="file" accept=".pdf,.docx,.txt,.xlsx,.pptx" onChange={(event) => void attach(event.target.files?.[0])} />
        <button type="button" className="icon-button" aria-label="Joindre un document" disabled={uploading} onClick={() => fileRef.current?.click()}>{uploading ? <RefreshCw className="spin" size={18} /> : <FilePlus2 size={20} />}</button>
        <textarea value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="Décrivez la situation juridique à analyser…" rows={2} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); event.currentTarget.form?.requestSubmit(); } }} />
        <button className="send" type="submit" disabled={busy || !question.trim()} aria-label="Envoyer"><Send size={19} /></button>
      </form>
      <p className="disclaimer">Aide à l’analyse — vérifiez les sources avant toute décision administrative.</p>
    </section>
  );
}

function DocumentsPage({ isAdmin }: { isAdmin: boolean }) {
  const [documents, setDocuments] = useState<Array<{ id: string; filename: string; category: string; size: number }>>([]);
  const [templates, setTemplates] = useState<Array<{ id: string; name: string; version: string }>>([]);
  const [generated, setGenerated] = useState<Array<{ id: string; filename: string; pdf_status: string }>>([]);
  const [error, setError] = useState("");
  const load = async () => {
    const [nextDocuments, nextTemplates, nextGenerated] = await Promise.all([
      api<typeof documents>("/documents"),
      api<typeof templates>("/templates"),
      api<typeof generated>("/generated-documents"),
    ]);
    setDocuments(nextDocuments); setTemplates(nextTemplates); setGenerated(nextGenerated);
  };
  useEffect(() => { void load(); }, []);
  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    const data = new FormData(event.currentTarget);
    try { await api("/documents", { method: "POST", body: data }); event.currentTarget.reset(); await load(); }
    catch (reason) { setError((reason as Error).message); }
  }
  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    const form = new FormData(event.currentTarget);
    try {
      const fields = parseTemplateFields(String(form.get("fields") || "{}"));
      await api("/generated-documents", { method: "POST", body: JSON.stringify({ template_id: form.get("template_id"), filename: form.get("filename"), fields, export_pdf: form.get("export_pdf") === "on" }) });
      event.currentTarget.reset(); await load();
    } catch (reason) { setError((reason as Error).message); }
  }
  return <section className="content-page"><header className="page-header"><div><p className="eyebrow">GESTION DOCUMENTAIRE</p><h2>Documents</h2></div></header><div className="panel"><h3>Pièces et références</h3><form className="upload-row" onSubmit={upload}><input type="file" name="file" accept=".pdf,.docx,.txt,.xlsx,.pptx" required /><select name="category"><option value="temporary">Temporaire</option>{isAdmin && <option value="reference">Référence durable</option>}</select><button className="primary" type="submit"><Upload size={16} /> Importer</button></form><div className="document-list">{documents.map((document) => <a key={document.id} href={`/api/v1/documents/${document.id}/download`}><Files size={18} /><span><strong>{document.filename}</strong><small>{document.category} · {formatFileSize(document.size)}</small></span></a>)}</div></div><div className="panel"><h3>Générer depuis un canevas</h3>{templates.length ? <form className="stack-form" onSubmit={generate}><select name="template_id" required>{templates.map((template) => <option key={template.id} value={template.id}>{template.name} · v{template.version}</option>)}</select><input name="filename" placeholder="Nom du document" required /><textarea name="fields" defaultValue={'{"objet":"Objet de la note","corps":"Contenu à insérer"}'} rows={4} aria-label="Champs JSON" /><label className="check"><input name="export_pdf" type="checkbox" defaultChecked /> Exporter également en PDF</label><button className="primary" type="submit"><FilePlus2 size={16} /> Générer</button></form> : <p className="muted">Un administrateur doit d’abord importer un canevas DOCX.</p>}<div className="document-list">{generated.map((document) => <div className="generated-row" key={document.id}><Files size={18} /><span><strong>{document.filename}</strong><small>PDF : {document.pdf_status}</small></span><a href={`/api/v1/generated-documents/${document.id}/docx`}>DOCX</a>{document.pdf_status === "complete" && <a href={`/api/v1/generated-documents/${document.id}/pdf`}>PDF</a>}</div>)}</div></div>{error && <p className="error admin-error">{error}</p>}</section>;
}

function WatchPage() {
  const [items, setItems] = useState<Array<{ id: string; title: string; summary: string; theme: string; relevance_score: number; source_url?: string; detected_at: string }>>([]);
  useEffect(() => { api<typeof items>("/watch").then(setItems); }, []);
  return <section className="content-page"><header className="page-header"><div><p className="eyebrow">NOUVEAUTÉS PERTINENTES</p><h2>Veille juridique</h2></div></header><div className="cards">{items.length ? items.map((item) => <article className="watch-card" key={item.id}><span>{Math.round(item.relevance_score * 100)} % pertinent</span><h3>{item.title}</h3><p>{item.summary}</p><small>{item.theme}</small>{item.source_url && <a href={item.source_url} target="_blank" rel="noreferrer">Consulter</a>}</article>) : <div className="panel muted">Aucune nouveauté indexée. Lancez une synchronisation depuis l’administration.</div>}</div></section>;
}

function AdminPage() {
  const [stats, setStats] = useState<CorpusStats | null>(null);
  const [sourceStatus, setSourceStatus] = useState<OfficialSourcesStatus | null>(null);
  const [checkingSources, setCheckingSources] = useState(false);
  const [users, setUsers] = useState<User[]>([]);
  const [templates, setTemplates] = useState<Array<{ id: string; name: string; version: string }>>([]);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    const [nextStats, nextUsers, nextTemplates, nextSources] = await Promise.all([
      api<CorpusStats>("/admin/corpus"),
      api<User[]>("/users"),
      api<typeof templates>("/templates"),
      api<OfficialSourcesStatus>("/admin/sources"),
    ]);
    setStats(nextStats); setUsers(nextUsers); setTemplates(nextTemplates); setSourceStatus(nextSources);
  }, []);
  useEffect(() => {
    void load().catch((reason: Error) => setError(reason.message));
    const timer = window.setInterval(() => { void load().catch((reason: Error) => setError(reason.message)); }, 15000);
    return () => window.clearInterval(timer);
  }, [load]);
  async function sync(sources = ["legifrance", "judilibre", "justice_administrative"]) { try { setError(""); const next = await api<Job>("/admin/sync", { method: "POST", body: JSON.stringify({ sources }) }); setJob(next); watchJob(next.id, (value) => { setJob(value); if (["complete", "failed"].includes(value.status)) void load(); if (value.status === "failed") setError(value.error ?? "La synchronisation a échoué."); }); } catch (reason) { setError((reason as Error).message); } }
  async function checkSources() {
    setCheckingSources(true); setError("");
    try { setSourceStatus(await api<OfficialSourcesStatus>("/admin/sources/check", { method: "POST" })); }
    catch (reason) { setError((reason as Error).message); }
    finally { setCheckingSources(false); }
  }
  async function createUser(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    try { await api("/users", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(event.currentTarget))) }); event.currentTarget.reset(); await load(); }
    catch (reason) { setError((reason as Error).message); }
  }
  async function uploadTemplate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError("");
    const data = new FormData(event.currentTarget);
    try { await api("/templates", { method: "POST", body: data }); event.currentTarget.reset(); await load(); }
    catch (reason) { setError((reason as Error).message); }
  }
  return <section className="content-page">
    <header className="page-header"><div><p className="eyebrow">PARAMÈTRES PROTÉGÉS</p><h2>Administration</h2></div></header>
    <div className="stat-grid">
      <div className="stat"><strong>{stats?.documents ?? "—"}</strong><span>documents juridiques</span></div>
      <div className="stat"><strong>{stats?.versions ?? "—"}</strong><span>versions conservées</span></div>
      <div className="stat"><strong>{stats?.indexed_chunks ?? "—"}</strong><span>passages indexés</span></div>
    </div>
    {stats && <div className={`panel index-status ${stats.semantic_ready ? "status-success" : "status-warning"}`}>
      <h3>{stats.semantic_ready ? "Recherche documentaire prête" : stats.index.profile.provider === "hash" ? "Recherche encore en mode de test" : "Index documentaire à préparer"}</h3>
      <p>{stats.semantic_ready ? "La recherche par le sens est active. Les sources retrouvées restent à vérifier avant une décision." : "La recherche par le sens ne peut pas encore être considérée comme prête. Vérifiez le corpus et reconstruisez l’index si nécessaire."}</p>
      <details><summary>Détails de l’index</summary><p>Moteur : {stats.index.profile.provider} · État : {stats.index.state} · {stats.chunks} passages conservés</p><p>Profil : <code>{stats.profile_id}</code></p>{stats.index.reasons.map((reason) => <p key={reason}>{reason}</p>)}</details>
    </div>}
    <div className="panel source-monitor">
      <div className="source-monitor-heading"><div><h3>Sources officielles</h3><p className="muted">Les identifiants configurés et les accès réellement vérifiés sont présentés séparément.</p></div><button className="quiet-button" onClick={() => void checkSources()} disabled={checkingSources}><RefreshCw size={16} className={checkingSources ? "spin" : ""} /> {checkingSources ? "Vérification…" : "Vérifier les accès"}</button></div>
      {sourceStatus && <>
        <p className="source-authentication">PISTE : {sourceStatus.authentication.configured ? "identifiants configurés" : "identifiants absents"} · Authentification : {sourceStatus.authentication.validated ? "vérifiée" : "non vérifiée"}. {sourceStatus.automatic_enabled ? `Mises à jour programmées toutes les ${sourceStatus.interval_hours} heures.` : "Mises à jour automatiques désactivées."}</p>
        <div className="source-grid">{sourceStatus.sources.map((source) => <article className="source-status-card" key={source.id}>
          <h4>{source.label}</h4>
          <span className={`source-state ${source.connection.validated === true ? "status-success" : "status-warning"}`}>{!source.connection.configured ? "Identifiants absents" : source.connection.validated === true ? "Accès vérifié" : source.connection.validated === false ? "Accès refusé ou indisponible" : "Accès à vérifier"}</span>
          <p>{source.id === "historical_administrative" ? "Import manuel uniquement" : source.automatic ? `Mise à jour toutes les ${sourceStatus.interval_hours} heures` : "Mise à jour automatique désactivée"}</p>
          <p>Dernière vérification d’accès : {source.connection.checked_at ? new Date(utcTimestampMillis(source.connection.checked_at)).toLocaleString("fr-FR") : "aucune depuis le démarrage"}</p>
          <p>Dernière mise à jour complète : {source.last_complete_at ? new Date(utcTimestampMillis(source.last_complete_at)).toLocaleString("fr-FR") : "aucune enregistrée"}</p>
          {source.last_run && <p>Dernière tentative : {({ complete: "terminée", partial: "partielle", failed: "en échec", running: "en cours", queued: "en attente" } as Record<string, string>)[source.last_run.status] ?? source.last_run.status} · {source.last_run.texts_added + source.last_run.cases_added} ajouts, {source.last_run.texts_modified} modifications</p>}
          {source.connection.error && <p className="error">{source.connection.error}</p>}
          {source.last_run && source.last_run.errors.length > 0 && <details><summary>{source.last_run.errors.length} erreur(s) de mise à jour</summary><ul>{source.last_run.errors.map((item, index) => <li key={index}>{item}</li>)}</ul></details>}
        </article>)}</div>
      </>}
    </div>
    <div className="admin-grid">
      <div className="panel"><h3>Base juridique</h3><p className="muted">Récupère les codes prioritaires et les nouvelles décisions pertinentes depuis les API officielles. L’historique RH fait l’objet d’un import manuel séparé.</p><button className="primary" onClick={() => void sync()} disabled={job?.status === "queued" || job?.status === "running"}><RefreshCw className={job?.status === "running" ? "spin" : ""} size={16} /> Mettre à jour la base juridique</button><button className="quiet-button" onClick={() => void sync(["historical_administrative"])} disabled={job?.status === "queued" || job?.status === "running"}>Importer l’historique RH depuis 2007</button>{job && <p>État : {job.status} · {job.progress}%</p>}</div>
      <div className="panel"><h3>Ajouter un utilisateur</h3><form className="stack-form" onSubmit={createUser}><input name="display_name" placeholder="Nom affiché" required /><input name="username" placeholder="identifiant" required /><input name="password" type="password" minLength={12} placeholder="Mot de passe initial" required /><select name="role"><option value="user">Utilisateur</option><option value="admin">Administrateur</option></select><button className="primary" type="submit">Créer le compte</button></form><p className="muted mini-list">{users.map((item) => `${item.display_name} (${item.role})`).join(" · ")}</p></div>
      <div className="panel"><h3>Ajouter un canevas Word</h3><form className="stack-form" onSubmit={uploadTemplate}><input name="name" placeholder="Nom du canevas" required /><input name="version" defaultValue="1" placeholder="Version" /><input name="file" type="file" accept=".docx" required /><textarea name="field_mapping_json" defaultValue={'{"objet":"{{objet}}","corps":"tag:corps"}'} rows={4} aria-label="Mapping des champs" /><small className="muted">Cibles acceptées : marqueur exact, <code>tag:nom</code> ou <code>bookmark:nom</code>.</small><button className="primary" type="submit"><Upload size={16} /> Importer le canevas</button></form><p className="muted mini-list">{templates.length ? templates.map((item) => `${item.name} v${item.version}`).join(" · ") : "Aucun canevas."}</p></div>
    </div>
    {error && <p className="error admin-error">{error}</p>}
  </section>;
}

export default function App() {
  const location = useLocation();
  const navigate = useNavigate();
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [page, setPage] = useState<Page>("chat");
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [historyQuery, setHistoryQuery] = useState("");
  const [mobile, setMobile] = useState(false);
  useEffect(() => {
    const conversationRoute = matchPath("/conversations/:conversationId", location.pathname);
    if (conversationRoute?.params.conversationId) {
      setActiveId(conversationRoute.params.conversationId);
      setPage("chat");
    } else if (location.pathname === "/documents") setPage("documents");
    else if (location.pathname === "/watch") setPage("watch");
    else if (location.pathname === "/admin") setPage("admin");
    else setPage("chat");
  }, [location.pathname]);
  useEffect(() => { api<User>("/auth/me").then(setUser).catch(() => setUser(null)); }, []);
  const refresh = useCallback(async () => { const rows = await api<Conversation[]>("/conversations"); setConversations(rows); setActiveId((current) => current ?? rows[0]?.id ?? null); }, []);
  useEffect(() => { if (user) void refresh(); }, [user, refresh]);
  function go(next: Page) { setPage(next); navigate(next === "chat" ? (activeId ? `/conversations/${activeId}` : "/") : `/${next}`); setMobile(false); }
  async function create() { const value = await api<Conversation>("/conversations", { method: "POST", body: JSON.stringify({ title: "Nouvelle conversation" }) }); await refresh(); setActiveId(value.id); setPage("chat"); navigate(`/conversations/${value.id}`); setMobile(false); }
  async function searchHistory(value: string) { setHistoryQuery(value); const rows = await api<Conversation[]>(`/conversations${value.trim() ? `?q=${encodeURIComponent(value.trim())}` : ""}`); setConversations(rows); }
  async function rename() { if (!activeId) return; const current = conversations.find((item) => item.id === activeId); const title = window.prompt("Nouveau titre", current?.title ?? ""); if (!title?.trim()) return; await api(`/conversations/${activeId}`, { method: "PATCH", body: JSON.stringify({ title: title.trim() }) }); await refresh(); }
  async function remove() { if (!activeId || !window.confirm("Supprimer cette conversation et ses pièces jointes ?")) return; await api(`/conversations/${activeId}`, { method: "DELETE" }); setActiveId(null); navigate("/"); await refresh(); }
  async function logout() { await api("/auth/logout", { method: "POST" }); setUser(null); }
  if (user === undefined) return <div className="center-card">Chargement sécurisé…</div>;
  if (!user) return <AuthScreen onAuthenticated={setUser} />;
  return <div className="app-shell"><button className="mobile-menu" onClick={() => setMobile(true)}><Menu /></button><aside className={mobile ? "sidebar open" : "sidebar"}><button className="mobile-close" onClick={() => setMobile(false)}><X /></button><div className="brand"><div className="brand-mark"><Scale size={21} /></div><div><strong>Assistant juridique</strong><small>Instance locale</small></div></div><button className="new-chat" onClick={create}><MessageSquarePlus size={17} /> Nouvelle conversation</button><label className="history-search"><Search size={15} /><input value={historyQuery} onChange={(event) => void searchHistory(event.target.value)} placeholder="Rechercher" /></label><nav className="history">{conversations.map((item) => <button className={item.id === activeId && page === "chat" ? "active" : ""} key={item.id} onClick={() => { setActiveId(item.id); setPage("chat"); navigate(`/conversations/${item.id}`); setMobile(false); }}>{item.title}</button>)}</nav><nav className="main-nav"><button className={page === "documents" ? "active" : ""} onClick={() => go("documents")}><Files size={17} /> Documents</button><button className={page === "watch" ? "active" : ""} onClick={() => go("watch")}><BookOpen size={17} /> Veille juridique</button>{user.role === "admin" && <button className={page === "admin" ? "active" : ""} onClick={() => go("admin")}><Settings size={17} /> Administration</button>}</nav><div className="profile"><div><strong>{user.display_name}</strong><small>{user.role === "admin" ? "Administrateur" : "Utilisateur"}</small></div><button onClick={logout} aria-label="Déconnexion"><LogOut size={17} /></button></div></aside><main className="workspace">{page === "chat" && <ChatPage activeId={activeId} refresh={refresh} onRename={rename} onDelete={remove} />}{page === "documents" && <DocumentsPage isAdmin={user.role === "admin"} />}{page === "watch" && <WatchPage />}{page === "admin" && user.role === "admin" && <AdminPage />}</main></div>;
}
