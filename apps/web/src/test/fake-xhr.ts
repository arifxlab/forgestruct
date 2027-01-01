export class FakeXMLHttpRequest {
  static instances: FakeXMLHttpRequest[] = [];

  readonly headers = new Map<string, string>();
  readonly upload: {
    onprogress: ((event: ProgressEvent) => void) | null;
  } = { onprogress: null };
  method = "";
  url = "";
  status = 0;
  responseText = "";
  retryAfter: string | null = null;
  withCredentials = true;
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;

  constructor() {
    FakeXMLHttpRequest.instances.push(this);
  }

  open(method: string, url: string): void {
    this.method = method;
    this.url = url;
  }

  setRequestHeader(name: string, value: string): void {
    this.headers.set(name.toLowerCase(), value);
  }

  send(_body: FormData): void {
    this.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 } as ProgressEvent);
  }

  getResponseHeader(name: string): string | null {
    return name.toLowerCase() === "retry-after" ? this.retryAfter : null;
  }

  respond(status: number, payload: unknown, retryAfter: string | null = null): void {
    this.retryAfter = retryAfter;
    this.status = status;
    this.responseText = JSON.stringify(payload);
    this.onload?.();
  }
}