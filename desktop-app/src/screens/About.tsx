import { useEffect, useState, type ChangeEvent } from "react";
import { Card } from "../components/Card";
import { Button } from "../components/Button";
import type { VaaniApiClient } from "../api/client";
import type { EngineStatus, SessionInfo, TranscriptResult } from "../api/types";
import "./About.css";

const FALLBACK_VERSION = "0.1.0";

export interface AboutProps {
  apiClient: VaaniApiClient;
  session: SessionInfo;
}

export function About({ apiClient, session }: AboutProps) {
  const [version, setVersion] = useState<string | null>(null);
  const [status, setStatus] = useState<EngineStatus | null>(null);
  const [transcribeResult, setTranscribeResult] = useState<TranscriptResult | null>(null);
  const [transcribeError, setTranscribeError] = useState<string | null>(null);
  const [transcribing, setTranscribing] = useState(false);

  useEffect(() => {
    apiClient.health().then((h) => setVersion(h.version), () => {});
    apiClient.status().then(setStatus, () => {});
  }, [apiClient]);

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) {
      return;
    }
    setTranscribing(true);
    setTranscribeError(null);
    setTranscribeResult(null);
    try {
      const result = await apiClient.transcribeFile(file);
      setTranscribeResult(result);
    } catch (err) {
      setTranscribeError(err instanceof Error ? err.message : "transcription failed");
    } finally {
      setTranscribing(false);
      event.target.value = "";
    }
  }

  return (
    <div className="vaani-about">
      <Card title="About Vaani">
        <dl className="vaani-about__facts">
          <dt>Version</dt>
          <dd>{version ?? FALLBACK_VERSION}</dd>
          <dt>Backend</dt>
          <dd>{apiClient.debugDescribe()}</dd>
          <dt>Session host:port</dt>
          <dd>
            {session.host}:{session.port}
          </dd>
          <dt>Engine state</dt>
          <dd>{status?.state ?? "unknown"}</dd>
          <dt>Whisper model</dt>
          <dd>{status?.model ?? "unknown"}</dd>
          <dt>Ollama/LLM available</dt>
          <dd>{status ? (status.llm_available ? "Yes" : "No") : "unknown"}</dd>
          <dt>Voice commands available</dt>
          <dd>{status ? (status.commands_available ? "Yes" : "No") : "unknown"}</dd>
        </dl>
      </Card>

      <Card title="Diagnostics">
        {/* TODO(6C): no backend support exists for this yet -- wire this button to a Tauri
            shell command that reveals the app-data folder (vaani/server/store.py's
            app_data_dir()) in the OS file explorer. */}
        <Button variant="secondary" disabled>
          Open log folder (coming soon)
        </Button>
      </Card>

      <Card title="Transcribe a WAV file">
        <p className="vaani-about__hint">
          Test the pipeline without holding the hotkey -- upload a 16-bit PCM WAV clip.
        </p>
        <label className="vaani-about__file-label" htmlFor="about-wav-upload">
          WAV file
        </label>
        <input
          id="about-wav-upload"
          type="file"
          accept=".wav,audio/wav"
          onChange={(e) => void handleFileChange(e)}
          disabled={transcribing}
        />
        {transcribing && <p className="vaani-about__hint">Transcribing...</p>}
        {transcribeError && (
          <p className="vaani-about__error" role="alert">
            {transcribeError}
          </p>
        )}
        {transcribeResult && (
          <div className="vaani-about__result">
            <p>
              <strong>Final:</strong> {transcribeResult.final_text}
            </p>
            <p>
              <strong>Raw:</strong> {transcribeResult.raw_text}
            </p>
            <p>
              <strong>Language:</strong> {transcribeResult.language} &middot;{" "}
              <strong>Path:</strong> {transcribeResult.path}
            </p>
          </div>
        )}
      </Card>
    </div>
  );
}
