export type User = {
  id: string;
  username: string;
  display_name: string;
  role: "user" | "admin";
  active: boolean;
};

export type Conversation = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
};

export type Source = {
  key: string;
  title: string;
  excerpt: string;
  source_url?: string;
  score: number;
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  status: string;
  created_at: string;
  response_seconds: number | null;
  sources: Source[];
};

export type ConversationDetail = Conversation & { messages: Message[] };

export type Job = {
  id: string;
  kind: string;
  status: "queued" | "running" | "complete" | "failed" | "cancelled";
  progress: number;
  result_json?: string;
  error?: string;
  created_at?: string;
};

function cookie(name: string): string {
  const item = document.cookie
    .split("; ")
    .find((value) => value.startsWith(`${name}=`));
  return item ? decodeURIComponent(item.split("=").slice(1).join("=")) : "";
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers.set("X-CSRF-Token", cookie("legal_csrf"));
  }
  const response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: "include" });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail));
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export function watchJob(jobId: string, onUpdate: (job: Job) => void): () => void {
  const source = new EventSource(`/api/v1/jobs/${jobId}/events`, { withCredentials: true });
  source.addEventListener("job", (event) => {
    const job = JSON.parse((event as MessageEvent).data) as Job;
    onUpdate(job);
    if (["complete", "failed", "cancelled"].includes(job.status)) source.close();
  });
  source.onerror = () => source.close();
  return () => source.close();
}
