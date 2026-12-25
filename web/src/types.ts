export type Row = {
  id: string;
  revision: number;
  deleted: boolean;
  timestamp: string;
  subject: string;
  relation: string;
  target: string;
  fact: string;
  source: string;
  actor?: {
    /** Credential name; only on changes recorded before KG-42. */
    principal?: string;
    ip: string;
    agent: string;
    client: string;
  } | null;
  operation?: string;
};
export type Summary = Pick<
  Row,
  "id" | "subject" | "relation" | "target" | "revision"
> & {
  /** Search only: local ranking score, comparable within one search. */
  score?: number;
  /** Search only: asked words the record contains / lacks. */
  matched?: string[];
  unmatched?: string[];
  /** Search with past revisions: this hit is an older version of a live record. */
  superseded?: boolean;
  current_revision?: number;
};
export type Api = <T>(
  method: string,
  args?: Record<string, unknown>,
) => Promise<T>;
