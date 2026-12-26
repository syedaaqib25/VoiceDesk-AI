import { useEffect, useState } from "react";

export function useSettings<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [revision, retry] = useState(0);
  useEffect(() => {
    let current = true;
    load().then((value) => {
      if (current) setData(value);
    }).catch((err) => {
      if (current) setError(err instanceof Error ? err.message : "Could not load settings.");
    });
    return () => { current = false; };
  }, [load, revision]);

  const pending = error ? <div className="desk-feedback" role="alert">{error}
    <button type="button" className="desk-btn ml-3" onClick={() => { setError(""); retry(revision + 1); }}>Retry</button>
  </div> : <p role="status" className="desk-feedback">Loading workspace settings…</p>;
  return { data, setData, pending };
}

export function Feedback({ error, success }: { error: string; success: string }) {
  if (!error && !success) return null;
  return <p role={error ? "alert" : "status"} className="save-result">{error || success}</p>;
}
