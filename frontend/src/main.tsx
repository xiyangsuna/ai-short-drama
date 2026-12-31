import React, {useCallback, useEffect, useMemo, useState} from "react";
import {createRoot} from "react-dom/client";

// 与后端 app/storyboard.py 的 RATES 保持一致（本地预估费率，非真实报价）
const RATES: Record<string, {resolution: string; credits_per_sec: number}> = {
  draft_480p: {resolution: "480x854", credits_per_sec: 2},
  final_720p: {resolution: "720x1280", credits_per_sec: 6},
  final_1080p: {resolution: "1080x1920", credits_per_sec: 10},
};
const STEPS = ["选题", "剧本", "角色卡", "分镜", "生图", "生视频", "配音/字幕", "成片"];
const CAMERA_KEYWORDS = ["推", "拉", "摇", "移", "跟", "环绕", "升降", "固定"];

async function api(path: string, init?: RequestInit) {
  const resp = await fetch(path, {
    headers: {"Content-Type": "application/json"},
    ...init,
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => ({}));
    throw new Error(body.detail || `${resp.status}`);
  }
  return resp.json();
}

// 与后端 validate_shot 同规则，前端本地即时校验（后端保存时会再次校验）
function validateShot(s: any): string[] {
  const v: string[] = [];
  if (!(s.duration_sec >= 4 && s.duration_sec <= 15)) v.push("时长须在4-15秒");
  const sentences = (s.dialogue || "").split(/(?<=[。！？!?])/).filter((x: string) => x.trim());
  if (sentences.length > 2) v.push("台词≤2句");
  if (/[；;]/.test(s.action || "") || (s.action || "").includes("同时")) v.push("只允许1个动作");
  const hits = CAMERA_KEYWORDS.filter(k => (s.camera || "").includes(k));
  if (hits.length !== 1) v.push("只允许1个运镜");
  return v;
}

const box: React.CSSProperties = {
  border: "1px solid #e3e6ea", borderRadius: 12, padding: 16, marginBottom: 16, background: "#fff",
};
const btn: React.CSSProperties = {padding: "6px 14px", cursor: "pointer"};
const input: React.CSSProperties = {padding: 6, width: "100%"};

function App() {
  const [health, setHealth] = useState<any>(null);
  const [projects, setProjects] = useState<any[]>([]);
  const [projectId, setProjectId] = useState<number | null>(null);
  const [newTitle, setNewTitle] = useState("都市逆袭：隐藏大佬");
  const [newGenre, setNewGenre] = useState("都市逆袭");
  const [script, setScript] = useState<any>(null);
  const [characters, setCharacters] = useState<any[]>([]);
  const [charForm, setCharForm] = useState({name: "", appearance: "", costume: "", voice: "", reference_image: "", seed: ""});
  const [shots, setShots] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [costs, setCosts] = useState<any>(null);
  const [exportInfo, setExportInfo] = useState<any>(null);
  const [error, setError] = useState("");
  const currentProject = projects.find(p => p.id === projectId);

  const loadProjects = useCallback(async () => {
    const data = await api("/api/projects");
    setProjects(data.items);
  }, []);

  const loadProjectData = useCallback(async (pid: number) => {
    const chars = await api(`/api/characters?project_id=${pid}`);
    setCharacters(chars.items);
    const jobData = await api(`/api/jobs?project_id=${pid}`);
    setJobs(jobData.items);
    const costData = await api(`/api/costs?project_id=${pid}`).catch(() => null);
    setCosts(costData);
  }, []);

  useEffect(() => {
    fetch("/health").then(r => r.json()).then(setHealth).catch(() => {});
    loadProjects().catch(() => {});
  }, [loadProjects]);

  useEffect(() => {
    if (projectId) loadProjectData(projectId).catch(e => setError(String(e.message || e)));
  }, [projectId, loadProjectData]);

  async function createProject() {
    try {
      const p = await api("/api/projects", {
        method: "POST",
        body: JSON.stringify({title: newTitle, genre: newGenre, episodes: 3}),
      });
      await loadProjects();
      setProjectId(p.id);
      setScript(null); setShots([]);
    } catch (e: any) { setError(e.message); }
  }

  async function genScript() {
    if (!projectId) return;
    try {
      const s = await api("/api/scripts/generate", {
        method: "POST",
        body: JSON.stringify({title: newTitle, genre: newGenre, episodes: 3, project_id: projectId}),
      });
      setScript(s);
      const board = await api("/api/storyboards", {
        method: "POST", body: JSON.stringify({project_id: projectId}),
      });
      setShots(board.shots);
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function addCharacter() {
    if (!projectId || !charForm.name) return;
    try {
      await api("/api/characters", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId, ...charForm,
          seed: charForm.seed === "" ? null : Number(charForm.seed),
        }),
      });
      setCharForm({name: "", appearance: "", costume: "", voice: "", reference_image: "", seed: ""});
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function toggleLock(c: any) {
    try {
      await api(`/api/characters/${c.id}/lock`, {
        method: "POST", body: JSON.stringify({locked: !c.locked}),
      });
      if (projectId) await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function saveShot(s: any) {
    try {
      const updated = await api(`/api/shots/${s.id}`, {
        method: "PUT",
        body: JSON.stringify({
          duration_sec: Number(s.duration_sec), camera: s.camera,
          dialogue: s.dialogue, prompt: s.prompt, action: s.action,
        }),
      });
      setShots(prev => prev.map(x => (x.id === s.id ? updated : x)));
      if (projectId) await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function createJob(shot: any) {
    try {
      await api("/api/jobs", {
        method: "POST",
        body: JSON.stringify({project_id: projectId, shot_id: shot.id, type: "video", tier: "draft_480p", prompt: shot.prompt}),
      });
      if (projectId) await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function switchStage(stage: string) {
    if (!projectId) return;
    try {
      await api(`/api/projects/${projectId}/stage`, {
        method: "POST", body: JSON.stringify({stage, note: "前端切换"}),
      });
      await loadProjects();
    } catch (e: any) { setError(e.message); }
  }

  async function exportEpisode() {
    if (!projectId) return;
    try {
      const data = await api(`/api/projects/${projectId}/episodes/1/export`, {
        method: "POST", body: JSON.stringify({subtitle_mode: "external", use_tts: true, distribution: true}),
      });
      setExportInfo(data);
    } catch (e: any) { setError(e.message); }
  }

  async function approveJob(job: any, approved: boolean) {
    try {
      await api(`/api/jobs/${job.id}/approve`, {
        method: "POST", body: JSON.stringify({approved}),
      });
      if (projectId) await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  const totals = useMemo(() => {
    const duration = shots.reduce((sum, s) => sum + Number(s.duration_sec || 0), 0);
    const draft = shots.reduce((sum, s) => sum + Number(s.duration_sec || 0) * RATES.draft_480p.credits_per_sec, 0);
    const final = shots.reduce((sum, s) => sum + Number(s.duration_sec || 0) * RATES.final_720p.credits_per_sec, 0);
    return {duration, draft, final};
  }, [shots]);

  return (
    <main style={{fontFamily: "system-ui", background: "#fff", color: "#111", padding: 24, maxWidth: 1080, margin: "0 auto"}}>
      <h1>AI短剧 · 短视频 · 漫剧工坊 <small style={{color: "#888"}}>v0.2 工作台</small></h1>
      <p>流水线：{STEPS.join(" → ")} · 成片口径 720x1280 竖屏</p>
      <p>后端：{health ? `ok · engine=${health.engine} · video=${health.video_provider} · db=${health.db}` : "未连接"}
        {health && health.engine === "rule" && <span style={{color: "#b45309"}}>（rule 为模板降级，非真实 LLM）</span>}
      </p>
      {error && <p style={{color: "#c00"}}>错误：{error}</p>}

      <section style={box}>
        <h2>项目</h2>
        <div style={{display: "flex", gap: 8, flexWrap: "wrap"}}>
          <input value={newTitle} onChange={e => setNewTitle(e.target.value)} style={{padding: 6, width: 260}} />
          <input value={newGenre} onChange={e => setNewGenre(e.target.value)} style={{padding: 6, width: 120}} />
          <button style={btn} onClick={createProject}>新建项目</button>
          <select value={projectId ?? ""} onChange={e => setProjectId(Number(e.target.value) || null)} style={{padding: 6}}>
            <option value="">选择已有项目</option>
            {projects.map(p => <option key={p.id} value={p.id}>#{p.id} {p.title}（{p.genre}）</option>)}
          </select>
          <button style={btn} onClick={genScript} disabled={!projectId}>生成剧本+分镜</button>
        </div>
        {currentProject && <p style={{fontSize: 14}}>生产阶段：<b>{currentProject.production_stage === "full" ? "全量生产（full）" : "样片先行（sample，仅前3集可建生成任务）"}</b>
          <button style={{...btn, marginLeft: 8}} onClick={() => switchStage(currentProject.production_stage === "full" ? "sample" : "full")}>
            切换为{currentProject.production_stage === "full" ? "样片" : "全量"}</button>
          <button style={{...btn, marginLeft: 8}} onClick={exportEpisode}>导出整集（第1集，含分发包）</button>
        </p>}
        {exportInfo && <p style={{fontSize: 14}}>已导出：{exportInfo.export.file_path} · 时长 {exportInfo.probe.duration_sec}s · {exportInfo.probe.width}x{exportInfo.probe.height} · 配音 {exportInfo.export.audio_engine}
          {exportInfo.export.test_material_reuse && <span style={{color: "#b45309"}}>（含测试素材复用标注）</span>}
          {exportInfo.distribution && <> · 分发包：{exportInfo.distribution.dir}</>}
        </p>}
      </section>

      {projectId && (
        <section style={box}>
          <h2>角色卡（锁定后描述自动注入每镜提示词）</h2>
          <div style={{display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, marginBottom: 8}}>
            {(["name", "appearance", "costume", "voice", "reference_image", "seed"] as const).map(f => (
              <label key={f} style={{fontSize: 12}}>{f}
                <input style={input} value={charForm[f]} onChange={e => setCharForm({...charForm, [f]: e.target.value})} />
              </label>
            ))}
          </div>
          <button style={btn} onClick={addCharacter}>添加角色卡</button>
          {characters.map(c => (
            <div key={c.id} style={{marginTop: 10, fontSize: 14}}>
              <b>{c.name}</b> v{c.version} · {c.appearance} · {c.costume} · 音色 {c.voice || "-"}
              {c.seed != null && <> · seed={c.seed}</>} {c.reference_image && <>· 参考图 {c.reference_image}</>}
              <button style={{...btn, marginLeft: 8}} onClick={() => toggleLock(c)}>{c.locked ? "已锁定（点击解锁）" : "未锁定（点击锁定）"}</button>
            </div>
          ))}
          {characters.length === 0 && <p style={{color: "#888"}}>暂无角色卡。未锁定的角色卡不会注入分镜。</p>}
        </section>
      )}

      {script && (
        <section style={box}>
          <h2>剧本 <span style={{background: "#fff4e5", border: "1px solid #f5d9a8", borderRadius: 999, padding: "1px 10px", fontSize: 12}}>engine={script.engine} · AI生成</span></h2>
          {script.note && <p style={{color: "#b45309"}}>{script.note}</p>}
          {script.episodes.map((e: any) => (
            <div key={e.episode} style={{marginBottom: 8}}>
              <b>第{e.episode}集</b> 钩子：{e.hook}｜冲突：{e.conflict}｜反转：{e.twist}｜结尾钩子：{e.ending_hook}
            </div>
          ))}
        </section>
      )}

      {shots.length > 0 && (
        <section style={box}>
          <h2>分镜表（行内可编辑，违规标红）</h2>
          <p>总时长 {totals.duration}s · 预计成本 草稿480p {totals.draft} credits / 成片720p {totals.final} credits（本地预估费率）</p>
          <table style={{width: "100%", borderCollapse: "collapse", fontSize: 13}}>
            <thead><tr>{["镜", "时长s", "景别", "运镜", "动作", "台词", "衔接", "操作"].map(h => <th key={h} style={{textAlign: "left", borderBottom: "1px solid #ddd", padding: 4}}>{h}</th>)}</tr></thead>
            <tbody>
              {shots.map(s => {
                const v = validateShot(s);
                return (
                  <tr key={s.id ?? s.shot} style={{background: v.length ? "#fff1f1" : undefined}}>
                    <td style={{padding: 4}}>{s.shot}</td>
                    <td><input style={{width: 52}} type="number" value={s.duration_sec}
                      onChange={e => setShots(prev => prev.map(x => x === s ? {...x, duration_sec: e.target.value} : x))} /></td>
                    <td style={{padding: 4}}>{s.scale}</td>
                    <td><input style={{width: 64}} value={s.camera}
                      onChange={e => setShots(prev => prev.map(x => x === s ? {...x, camera: e.target.value} : x))} /></td>
                    <td><input style={{width: 130}} value={s.action}
                      onChange={e => setShots(prev => prev.map(x => x === s ? {...x, action: e.target.value} : x))} /></td>
                    <td><input style={{width: 170}} value={s.dialogue}
                      onChange={e => setShots(prev => prev.map(x => x === s ? {...x, dialogue: e.target.value} : x))} />
                      {v.length > 0 && <div style={{color: "#c00"}}>{v.join("；")}</div>}</td>
                    <td style={{padding: 4}}>{s.tail_frame_ref ? `尾帧→${s.tail_frame_ref}` : "-"}</td>
                    <td style={{whiteSpace: "nowrap"}}>
                      <button style={btn} onClick={() => saveShot(s)}>保存</button>
                      <button style={btn} onClick={() => createJob(s)}>生成本镜 · 预估 {Math.round(Number(s.duration_sec || 0) * RATES.draft_480p.credits_per_sec)} credits</button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
      )}

      {projectId && (
        <section style={box}>
          <h2>任务与成本</h2>
          {jobs.length === 0 && <p style={{color: "#888"}}>暂无生成任务。在分镜表点「建任务」创建。</p>}
          {jobs.map(j => (
            <div key={j.id} style={{fontSize: 14, marginBottom: 6}}>
              任务#{j.id} 镜{j.shot_id ?? "-"} · {j.tier} · provider={j.provider} · 状态 {j.status} · 审批 {j.approval}{j.unit_estimate != null && <> · 预估 {j.unit_estimate} credits</>}
              {j.status === "pending_approval" && <>
                <button style={{...btn, marginLeft: 8}} onClick={() => approveJob(j, true)}>批准</button>
                <button style={btn} onClick={() => approveJob(j, false)}>拒绝</button>
              </>}
              <span style={{color: "#888"}}> {j.note}</span>
            </div>
          ))}
          {costs && <p>账本（后端落库）：草稿 {costs.totals.draft_480p} credits · 成片 {costs.totals.final_720p} credits · 合计 {costs.totals.grand_total} credits
            · 废片率 {costs.waste_rate != null ? `${Math.round(costs.waste_rate * 100)}%（失败 ${costs.attempts.failed}/${costs.attempts.total} 次）` : "-"}
            · 成品分钟成本（含废片） {costs.cost_per_finished_minute_incl_waste ?? "暂无成片"}</p>}
        </section>
      )}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<React.StrictMode><App /></React.StrictMode>);
