import React, {useCallback, useEffect, useMemo, useRef, useState} from "react";
import {createRoot} from "react-dom/client";
import "./theme.css";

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
    // 后端 detail 可能是字符串、{message, missing[]} 结构或 422 数组：
    // 一律转成友好文案，绝不把对象原样渲染成 [object Object]（E2E 实测修复）
    const d: any = (body as any)?.detail;
    let msg: string;
    if (typeof d === "string" && d) msg = d;
    else if (d && typeof d === "object" && !Array.isArray(d)) {
      msg = String(d.message || "请求未成功");
      if (Array.isArray(d.missing) && d.missing.length) {
        msg += `（缺 ${d.missing.length} 项：${d.missing.map((m: any) => m.reason || m.shot || "").filter(Boolean).slice(0, 3).join("；")}）`;
      }
    } else if (Array.isArray(d) && d.length) {
      msg = String(d[0]?.msg || "提交内容有误，请检查后重试");
    } else msg = `请求未成功（${resp.status}），请稍后重试`;
    throw new Error(msg);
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

// 任务状态徽标分色：pending 灰 / approved 紫 / completed 绿 / failed 红
function jobBadge(status: string): {cls: string; label: string} {
  switch (status) {
    case "completed": return {cls: "bx-badge bx-badge-green", label: "已完成"};
    case "failed": return {cls: "bx-badge bx-badge-red", label: "失败"};
    case "rejected": return {cls: "bx-badge bx-badge-red", label: "已拒绝"};
    case "approved": return {cls: "bx-badge bx-badge-violet", label: "已批准 · 待生成"};
    case "awaiting_agent": return {cls: "bx-badge bx-badge-violet", label: "生成中"};
    case "pending_approval": return {cls: "bx-badge bx-badge-gray", label: "待审批"};
    default: return {cls: "bx-badge bx-badge-gray", label: status};
  }
}
const RUNNING_STATUSES = ["approved", "awaiting_agent"];

// ---------- G13 字幕：SRT 解析为 cues（放映室同步显示用） ----------

function _srtTimeToSec(t: string): number {
  const m = t.trim().match(/(\d+):(\d+):(\d+)[,.](\d+)/);
  if (!m) return 0;
  return Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]) + Number(m[4]) / 1000;
}

function parseSrt(text: string): {start: number; end: number; text: string}[] {
  const cues: {start: number; end: number; text: string}[] = [];
  for (const block of text.replace(/\r\n/g, "\n").split(/\n\s*\n/)) {
    const lines = block.split("\n").map(x => x.trim()).filter(Boolean);
    const timeIdx = lines.findIndex(l => l.includes("-->"));
    if (timeIdx < 0) continue;
    const [a, b] = lines[timeIdx].split("-->");
    const body = lines.slice(timeIdx + 1).join(" ");
    if (body) cues.push({start: _srtTimeToSec(a), end: _srtTimeToSec(b), text: body});
  }
  return cues;
}

// 媒体 ref 是否可直接被浏览器加载（http(s) / 站内路径 / data URI）；
// 形如 refs/xxx.mp4 的本地相对路径不是 URL，不拿去当图片地址编造呈现。
function _isDirectUrl(ref: string): boolean {
  return /^(https?:)?\/\//i.test(ref) || ref.startsWith("/") || ref.startsWith("data:");
}
function _isImageRef(ref: string): boolean {
  return /\.(png|jpe?g|webp|gif|avif)(\?|#|$)/i.test(ref);
}

// ---------- G11 分镜格视图 ----------

function GridShotMedia({s}: {s: any}) {
  const head = s.head_frame_ref || "";
  if (head && _isDirectUrl(head) && _isImageRef(head)) {
    return <img className="bx-grid-media" src={head} alt={`镜${s.shot}首帧`} />;
  }
  if (head && _isDirectUrl(head) && !_isImageRef(head)) {
    return <video className="bx-grid-media" src={head} muted preload="metadata" />;
  }
  if (s.video_url) {
    // 有已选 take / video_ref 时用逐镜播放端点呈现首帧位（文件缺失时浏览器为空帧，不编造图）
    return <video className="bx-grid-media" src={s.video_url} muted preload="metadata" />;
  }
  return (
    <div className="bx-grid-placeholder">
      <span className="bx-grid-placeholder-num">镜 {s.shot}</span>
      <span>{s.scale || "景别未标注"}</span>
      {head && <span className="bx-grid-ref">首帧：{head}</span>}
      {!head && <span className="bx-grid-ref">暂无首帧素材</span>}
    </div>
  );
}

function StoryboardGrid({projectId, shots}: {projectId: number | null; shots: any[]}) {
  const [grid, setGrid] = useState<any>(null);
  const [gridErr, setGridErr] = useState("");

  useEffect(() => {
    if (!projectId) { setGrid(null); return; }
    let alive = true;
    api(`/api/projects/${projectId}/storyboard/grid`)
      .then(d => { if (alive) { setGrid(d); setGridErr(""); } })
      .catch(e => { if (alive) setGridErr(String(e.message || e)); });
    return () => { alive = false; };
  }, [projectId, shots.length]);

  // 后端格数据未到/失败时，用本地 shots 按 集→场景 自行分组兜底（同一分组口径）
  const episodes = useMemo(() => {
    if (grid?.episodes) return grid.episodes;
    const out: any[] = [];
    for (const epNo of [...new Set(shots.map(s => s.episode ?? 1))].sort((a, b) => a - b)) {
      const epShots = shots.filter(s => (s.episode ?? 1) === epNo);
      const scenes: any[] = [];
      for (const s of epShots) {
        const shotOut = {...s, selected_take: null,
          video_url: s.video_ref ? `/api/shots/${s.id}/video` : null};
        if (scenes.length && scenes[scenes.length - 1].scene === (s.scene ?? 1)) {
          scenes[scenes.length - 1].shots.push(shotOut);
        } else {
          scenes.push({scene: s.scene ?? 1, location: s.location || "",
            title: `场景${s.scene ?? 1} · ${s.location || "未标注地点"}`, shots: [shotOut]});
        }
      }
      out.push({episode: epNo, scenes});
    }
    return out;
  }, [grid, shots]);

  if (!episodes.length) {
    return <p style={{color: "var(--bx-muted)"}}>暂无分镜数据，格视图无可呈现内容。</p>;
  }
  return (
    <div className="bx-grid-wrap">
      {gridErr && <p style={{color: "var(--bx-muted)", fontSize: 13}}>格视图数据接口暂不可用（{gridErr}），已用本地分镜数据分组呈现。</p>}
      {episodes.map((ep: any) => (
        <div key={ep.episode} className="bx-grid-episode">
          <h3 className="bx-grid-ep-title">第{ep.episode}集</h3>
          {ep.scenes.map((g: any) => (
            <div key={g.scene} className="bx-grid-scene">
              <div className="bx-grid-scene-title">{g.title}
                <span className="bx-chip">{g.shots.length} 镜</span>
                {g.total_duration_sec != null && <span className="bx-chip">{g.total_duration_sec}s</span>}
              </div>
              <div className="bx-grid-cells">
                {g.shots.map((s: any, i: number) => {
                  const last = i === g.shots.length - 1;
                  return (
                    <article key={s.id ?? s.shot} className="bx-grid-cell">
                      <GridShotMedia s={s} />
                      <div className="bx-grid-cell-body">
                        <div className="bx-grid-cell-head">
                          <span className="bx-shot-num">镜 {s.shot}</span>
                          <span className="bx-chip">{s.scale}</span>
                          <span className="bx-chip">{s.camera}</span>
                          <span className="bx-chip">{s.duration_sec}s</span>
                        </div>
                        <p className="bx-grid-dialogue">{s.dialogue || "（无台词）"}</p>
                        {s.selected_take && <p className="bx-grid-ref">已选 take {s.selected_take.take_no}：{s.selected_take.video_ref}</p>}
                        {s.tail_frame_ref && <p className="bx-grid-ref">尾帧：{s.tail_frame_ref}</p>}
                      </div>
                      {!last && (
                        <div className={s.tail_frame_ref ? "bx-grid-link" : "bx-grid-link bx-grid-link-weak"}>
                          {s.tail_frame_ref
                            ? <>尾帧 → 首帧衔接<span className="bx-grid-link-arrow">➜</span></>
                            : <>顺序衔接（无尾帧记录）<span className="bx-grid-link-arrow">┄➜</span></>}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      ))}
    </div>
  );
}

// ---------- G13 放映室 ----------

function ScreeningRoom({projectId}: {projectId: number}) {
  const [data, setData] = useState<any>(null);
  const [loadErr, setLoadErr] = useState("");
  const [episode, setEpisode] = useState<number | null>(null);
  const [idx, setIdx] = useState(0);
  const [autoPlay, setAutoPlay] = useState(false);
  const [subOn, setSubOn] = useState(true);
  const [cues, setCues] = useState<{start: number; end: number; text: string}[]>([]);
  const [curTime, setCurTime] = useState(0);
  const videoRef = useRef<HTMLVideoElement>(null);
  const restoreRef = useRef<{key: string; index: number; time: number} | null>(null);

  const storageKey = (ep: number) => `screening:${projectId}:${ep}`;

  useEffect(() => {
    let alive = true;
    setData(null); setLoadErr("");
    api(`/api/projects/${projectId}/screening`)
      .then(d => {
        if (!alive) return;
        setData(d);
        const eps = d.episodes || [];
        const firstPlayable = eps.find((e: any) => e.items?.length) || eps[0];
        if (firstPlayable) setEpisode(firstPlayable.episode);
      })
      .catch(e => { if (alive) setLoadErr(String(e.message || e)); });
    return () => { alive = false; };
  }, [projectId]);

  const entry = useMemo(
    () => (data?.episodes || []).find((e: any) => e.episode === episode) || null,
    [data, episode]);
  const items: any[] = entry?.items || [];
  const item = items[Math.min(idx, Math.max(items.length - 1, 0))] || null;

  // 集内逐镜累计偏移：字幕 SRT 是整集时间轴，逐镜模式需用偏移对齐当前句
  const offsets = useMemo(() => {
    const out: number[] = []; let acc = 0;
    for (const it of items) { out.push(acc); acc += Number(it.duration_sec || 0); }
    return out;
  }, [items]);
  const totalDuration = entry?.total_duration_sec
    || items.reduce((sum: number, it: any) => sum + Number(it.duration_sec || 0), 0);
  const globalTime = (offsets[idx] || 0) + curTime;
  const currentCue = subOn
    ? cues.find(c => globalTime >= c.start && globalTime < c.end) || null
    : null;
  const progressPct = totalDuration > 0 ? Math.min(100, globalTime / totalDuration * 100) : 0;

  // 切集时读进度记忆（project+episode 维度）
  useEffect(() => {
    if (episode == null) return;
    let startIdx = 0, startTime = 0;
    try {
      const raw = localStorage.getItem(storageKey(episode));
      if (raw) {
        const saved = JSON.parse(raw);
        if (Number.isFinite(saved.index)) startIdx = Math.max(0, Number(saved.index));
        if (Number.isFinite(saved.time)) startTime = Math.max(0, Number(saved.time));
      }
    } catch { /* 记忆损坏时从头播放，不打扰用户 */ }
    restoreRef.current = {key: storageKey(episode), index: startIdx, time: startTime};
    setIdx(startIdx); setCurTime(0); setAutoPlay(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [episode, projectId, data]);

  // 拉字幕 SRT 并解析为 cues（开关只控制显示，cues 本身随集加载）
  useEffect(() => {
    if (!entry?.subtitles_url) { setCues([]); return; }
    let alive = true;
    fetch(entry.subtitles_url).then(r => r.text())
      .then(t => { if (alive) setCues(parseSrt(t)); })
      .catch(() => { if (alive) setCues([]); });
    return () => { alive = false; };
  }, [entry?.subtitles_url]);

  function handleLoadedMetadata() {
    const v = videoRef.current; const r = restoreRef.current;
    if (!v || !r || episode == null || r.key !== storageKey(episode)) return;
    if (r.index === idx && r.time > 0) {
      try { v.currentTime = r.time; } catch { /* 元数据未就绪时忽略，下次切集再恢复 */ }
    }
    restoreRef.current = null;
  }

  function handleTimeUpdate() {
    const v = videoRef.current;
    if (!v || episode == null) return;
    setCurTime(v.currentTime);
    try {
      localStorage.setItem(storageKey(episode),
        JSON.stringify({index: idx, time: v.currentTime}));
    } catch { /* localStorage 不可用时不阻断播放 */ }
  }

  function handleEnded() {
    if (idx < items.length - 1) { setIdx(idx + 1); setAutoPlay(true); setCurTime(0); }
  }

  function pickEpisode(ep: number) { setEpisode(ep); }
  function pickItem(i: number) { setIdx(i); setAutoPlay(true); setCurTime(0); }

  return (
    <section className="bx-card">
      <span className="bx-card-kicker">Screening Room · G13</span>
      <h2>放映室</h2>
      {loadErr && <p style={{color: "var(--bx-muted)"}}>放映数据暂时加载失败（{loadErr}），请稍后刷新重试。</p>}
      {!loadErr && !data && <p style={{color: "var(--bx-muted)"}}>放映数据加载中…</p>}
      {data && (data.episodes || []).length === 0 && (
        <p style={{color: "var(--bx-muted)"}}>{data.message || "放映室暂无可播放内容：先生成分镜视频或导出整集成片后再来放映。"}</p>
      )}
      {data && (data.episodes || []).length > 0 && (
        <>
          <div className="bx-screen-episodes" role="tablist" aria-label="选集">
            {data.episodes.map((e: any) => (
              <button key={e.episode} className={e.episode === episode ? "bx-btn bx-btn-primary" : "bx-btn"}
                onClick={() => pickEpisode(e.episode)}>
                第{e.episode}集{e.mode === "final" ? " · 成片" : e.mode === "shots" ? ` · 逐镜${e.item_count}镜` : " · 暂无可播"}
              </button>
            ))}
          </div>
          {entry && entry.mode === "empty" && (
            <p style={{color: "var(--bx-muted)"}}>{entry.message || "本集暂无可播放内容。"}</p>
          )}
          {entry && item && (
            <div className="bx-screen-stage">
              <video key={`${episode}-${idx}-${item.video_url}`} ref={videoRef} className="bx-screen-video"
                src={item.video_url} controls autoPlay={autoPlay} preload="auto"
                onLoadedMetadata={handleLoadedMetadata} onTimeUpdate={handleTimeUpdate}
                onEnded={handleEnded} />
              <div className="bx-screen-progress" aria-label="播放进度">
                <div className="bx-screen-progress-bar" style={{width: `${progressPct}%`}} />
              </div>
              <p className="bx-screen-meta">
                {entry.mode === "final"
                  ? <>成片（导出 #{item.export_id}）</>
                  : <>逐镜连播：第 {idx + 1} / {items.length} 镜（镜{item.shot} · {item.source === "selected_take" ? "已选 take" : "分镜视频"}）</>}
                {" · "}进度 {globalTime.toFixed(1)}s / {totalDuration}s
                <label className="bx-screen-subtoggle">
                  <input type="checkbox" checked={subOn} onChange={e => setSubOn(e.target.checked)} /> 字幕
                </label>
              </p>
              <div className="bx-screen-cue" aria-live="polite">
                {subOn ? (currentCue ? currentCue.text : "…") : "字幕已关闭"}
              </div>
              {entry.mode === "shots" && items.length > 1 && (
                <div className="bx-screen-shots">
                  {items.map((it: any, i: number) => (
                    <button key={it.shot_id} className={i === idx ? "bx-btn bx-btn-primary" : "bx-btn"}
                      style={{padding: "4px 10px", fontSize: 12}} onClick={() => pickItem(i)}>
                      镜{it.shot}
                    </button>
                  ))}
                </div>
              )}
              <p style={{fontSize: 12, color: "var(--bx-muted)", margin: "8px 0 0"}}>
                播放进度会自动记住（按项目+集数存本机），重新进入本集会从上次位置继续。
              </p>
            </div>
          )}
          {data.message && data.playable_episodes === 0 && (
            <p style={{color: "var(--bx-muted)"}}>{data.message}</p>
          )}
        </>
      )}
    </section>
  );
}

const box: React.CSSProperties = {
  border: "1px solid #e3e6ea", borderRadius: 12, padding: 16, marginBottom: 16, background: "#fff",
};
const btn: React.CSSProperties = {padding: "6px 14px", cursor: "pointer"};
const input: React.CSSProperties = {padding: 6, width: "100%"};

// G15 定价模板：数值来自差距清单公开口径（ReelShort 免费5–15集/约60 coins/整剧$10–$19锚、
// DramaBox 约50 coins/集、红果免费+广告单集价0），标注为参考值、可修改，非平台真实数据
const PRICING_TEMPLATES: Record<string, {label: string; note: string; apply: (f: any) => any}> = {
  reelshort: {label: "ReelShort", note: "免费约5–15集、约60 coins/集、整剧 $10–$19 锚（取中点，可改）",
    apply: f => ({...f, free_episodes: 10, coin_price_per_episode: 60, whole_price: "14.5", currency: "USD"})},
  dramabox: {label: "DramaBox", note: "约50 coins/集（其余参数无公开口径，保留当前输入，可改）",
    apply: f => ({...f, coin_price_per_episode: 50, currency: "USD"})},
  hongguo_free_ad: {label: "红果免费+广告", note: "单集价0，收入走广告假设 ad_revenue_per_view；免费集数自动设为总集数（全免费）",
    apply: f => ({...f, free_episodes: f.episodes, coin_price_per_episode: 0, whole_price: "", currency: "CNY"})},
};

function PricingPanel() {
  const [form, setForm] = useState<any>({
    template_id: "reelshort", episodes: 80, free_episodes: 10, coin_price_per_episode: 60,
    coins_per_currency_unit: 100, currency: "USD", whole_price: "14.5", viewers: 10000,
    free_to_paid_conversion: 0.05, paying_user_arpu: "", ad_revenue_per_view: 0,
    conservative_multiplier: 0.5, neutral_multiplier: 1.0, optimistic_multiplier: 1.5,
  });
  const [result, setResult] = useState<any>(null);
  const [err, setErr] = useState("");
  const set = (k: string, v: any) => setForm((f: any) => ({...f, [k]: v}));
  const numFields: [string, string][] = [
    ["episodes", "总集数 episodes"], ["free_episodes", "免费集数 free_episodes"],
    ["coin_price_per_episode", "单集金币价 coin_price_per_episode"],
    ["coins_per_currency_unit", "兑换比 coins_per_currency_unit（多少金币=1单位货币）"],
    ["viewers", "观看人数基数 viewers"],
    ["free_to_paid_conversion", "假设：免费→付费转化率（0–1）"],
    ["ad_revenue_per_view", "假设：每观看人次广告收入 ad_revenue_per_view"],
    ["conservative_multiplier", "假设：保守档倍数"], ["neutral_multiplier", "假设：中性档倍数"],
    ["optimistic_multiplier", "假设：乐观档倍数"],
  ];
  async function run() {
    setErr("");
    try {
      const data = await api("/api/pricing/simulate", {method: "POST", body: JSON.stringify({
        episodes: Number(form.episodes), free_episodes: Number(form.free_episodes),
        coin_price_per_episode: Number(form.coin_price_per_episode),
        coins_per_currency_unit: Number(form.coins_per_currency_unit), currency: form.currency,
        whole_price: form.whole_price === "" ? null : Number(form.whole_price),
        viewers: Number(form.viewers), template_id: form.template_id,
        assumptions: {
          free_to_paid_conversion: Number(form.free_to_paid_conversion),
          paying_user_arpu: form.paying_user_arpu === "" ? null : Number(form.paying_user_arpu),
          ad_revenue_per_view: Number(form.ad_revenue_per_view),
          conservative_multiplier: Number(form.conservative_multiplier),
          neutral_multiplier: Number(form.neutral_multiplier),
          optimistic_multiplier: Number(form.optimistic_multiplier),
        }})});
      setResult(data);
    } catch (e: any) { setErr(e.message); setResult(null); }
  }
  return (
    <section className="bx-card">
      <span className="bx-card-kicker">Distribution Pricing · G15</span>
      <h2>分发定价模拟（纯测算，不接支付）</h2>
      <p style={{color: "var(--bx-amber)", fontSize: 13}}>假设值，可修改，非真实数据：转化率、ARPU、广告收入与分档倍数均为假设输入；模板值为公开口径参考，可修改。</p>
      <div style={{display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10, margin: "14px 0"}}>
        <label style={{fontSize: 12}}>定价模板（公开口径参考，可改）
          <select className="bx-select" style={{width: "100%", marginTop: 4}} value={form.template_id}
            onChange={e => {const id = e.target.value; setForm((f: any) => PRICING_TEMPLATES[id].apply({...f, template_id: id}));}}>
            {Object.entries(PRICING_TEMPLATES).map(([id, t]) => <option key={id} value={id}>{t.label}</option>)}
          </select>
          <span style={{color: "var(--bx-muted)"}}>{PRICING_TEMPLATES[form.template_id].note}</span>
        </label>
        {numFields.map(([k, label]) => (
          <label key={k} style={{fontSize: 12, color: "var(--bx-muted)"}}>{label}
            <input className="bx-input" type="number" step="any" style={{width: "100%", marginTop: 4}}
              value={form[k]} onChange={e => set(k, e.target.value)} />
          </label>
        ))}
        <label style={{fontSize: 12, color: "var(--bx-muted)"}}>整剧打包价 whole_price（可选）
          <input className="bx-input" type="number" step="any" style={{width: "100%", marginTop: 4}}
            value={form.whole_price} onChange={e => set("whole_price", e.target.value)} />
        </label>
        <label style={{fontSize: 12, color: "var(--bx-muted)"}}>假设：付费用户 ARPU（可选，填了优先于逐集总价）
          <input className="bx-input" type="number" step="any" style={{width: "100%", marginTop: 4}}
            value={form.paying_user_arpu} onChange={e => set("paying_user_arpu", e.target.value)} />
        </label>
        <label style={{fontSize: 12, color: "var(--bx-muted)"}}>货币 currency
          <input className="bx-input" style={{width: "100%", marginTop: 4}} value={form.currency}
            onChange={e => set("currency", e.target.value)} />
        </label>
      </div>
      <button className="bx-btn bx-btn-primary" onClick={run}>开始测算</button>
      {err && <p className="bx-error">测算失败：{err}（请检查免费集数不超过总集数等输入）</p>}
      {result && (
        <div style={{marginTop: 14}}>
          <p style={{fontSize: 14}}>付费墙位置：<b>{result.paywall_position ? `第 ${result.paywall_position} 集开始付费` : "无付费墙（全免费）"}</b>
            ｜付费集数 {result.paid_episodes}｜单集实际价 {result.per_episode_currency_price} {result.currency}
            ｜逐集买全总价 {result.episode_purchase_total} {result.currency}
            {result.whole_price != null && <>｜整剧打包价 {result.whole_price} {result.currency}（{result.comparison.cheaper_option === "whole_series" ? "打包更便宜" : result.comparison.cheaper_option === "per_episode" ? "逐集更便宜" : "两者相等"}，差额 {result.comparison.saving}）</>}
          </p>
          <table className="bx-table">
            <thead><tr><th>档位（假设倍数）</th><th>有效转化率</th><th>模拟付费人数</th><th>付费收入</th><th>广告收入</th><th>总收入</th></tr></thead>
            <tbody>
              {result.revenue_scenarios.map((s: any) => (
                <tr key={s.tier}><td>{{conservative: "保守", neutral: "中性", optimistic: "乐观"}[s.tier as string] || s.tier} ×{s.multiplier}</td>
                  <td>{s.effective_conversion}</td><td>{s.paying_users}</td>
                  <td>{s.paid_revenue}</td><td>{s.ad_revenue}</td><td>{s.total_revenue}</td></tr>
              ))}
            </tbody>
          </table>
          <p style={{fontSize: 12, color: "var(--bx-amber)"}}>{result.note}；假设回显：{JSON.stringify(result.assumptions)}</p>
        </div>
      )}
    </section>
  );
}

// G17 多语言派生：翻译只走桥接任务（prompt_only 清单）或人工回填两条真路径；
// 回填前译文一律标 pending，绝不用原文冒充译文。回填输入为 textarea 粘贴 JSON。
const LOCALIZE_LANGS: Record<string, string> = {
  en: "EN · English", ja: "JA · 日本語", ko: "KO · 한국어", es: "ES · Español",
};
const LOCALIZE_STATUS: Record<string, string> = {
  pending_bridge: "待桥接翻译（pending_bridge）",
  awaiting_import: "已部分回填（awaiting_import）",
  done: "已完成（done）",
};

function LocalizedPanel({projectId}: {projectId: number}) {
  const [items, setItems] = useState<any[]>([]);
  const [episode, setEpisode] = useState(1);
  const [lang, setLang] = useState("en");
  const [lines, setLines] = useState<any>(null);
  const [importText, setImportText] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    const data = await api(`/api/projects/${projectId}/localized`).catch(() => null);
    setItems(data ? data.items : []);
  }, [projectId]);

  useEffect(() => { load(); }, [load]);

  async function derive() {
    setErr(""); setMsg("");
    try {
      const data = await api(`/api/projects/${projectId}/episodes/${episode}/localize`, {
        method: "POST", body: JSON.stringify({target_lang: lang}),
      });
      setMsg(data.created
        ? `已派生第 ${episode} 集 → ${lang.toUpperCase()}：共 ${data.total_lines} 条台词待译，已建桥接任务 #${data.bridge_job_id}（prompt_only 清单）；译文回填前全部标 pending，不会用原文冒充译文。`
        : `第 ${episode} 集 → ${lang.toUpperCase()} 已有派生记录（幂等，未重复创建）。`);
      await load();
      await viewLines(episode, lang);
    } catch (e: any) { setErr(`派生失败：${e.message}（请先确认该集已生成带台词的分镜）`); }
  }

  async function viewLines(ep: number, lg: string) {
    setErr("");
    try {
      const data = await api(`/api/projects/${projectId}/episodes/${ep}/localize/${lg}/lines`);
      setLines(data);
      setImportText(JSON.stringify({lines: data.items.map((ln: any) => ({
        line_id: ln.line_id, translated_text: ln.translated_text || "",
      }))}, null, 2));
    } catch (e: any) { setErr(`台词清单加载失败：${e.message}`); setLines(null); }
  }

  async function importLines() {
    if (!lines) return;
    setErr(""); setMsg("");
    let parsed: any;
    try {
      parsed = JSON.parse(importText);
    } catch {
      setErr("回填内容不是合法 JSON：请粘贴 {\"lines\":[{\"line_id\":1,\"translated_text\":\"…\"}]} 格式，空译文会被后端拒绝。");
      return;
    }
    const arr = Array.isArray(parsed) ? parsed : parsed.lines;
    if (!Array.isArray(arr) || arr.length === 0) {
      setErr("回填内容里没有 lines 数组：请至少填一条真实译文。");
      return;
    }
    try {
      const data = await api(
        `/api/projects/${projectId}/episodes/${lines.origin_episode}/localize/${lines.target_lang}/import`,
        {method: "POST", body: JSON.stringify({lines: arr.map((x: any) => ({
          line_id: Number(x.line_id), translated_text: String(x.translated_text ?? "")}))})});
      setMsg(data.status === "done"
        ? `回填完成：${data.translated_count}/${data.total_lines} 条已译，派生状态 done，可下载目标语言字幕。`
        : `已回填 ${data.translated_count}/${data.total_lines} 条，状态 awaiting_import，还差 ${data.pending_count} 条；未齐前字幕端点会返回 409，不会用原文凑数。`);
      await load();
      await viewLines(lines.origin_episode, lines.target_lang);
    } catch (e: any) { setErr(`回填失败：${e.message}`); }
  }

  return (
    <section className="bx-card">
      <span className="bx-card-kicker">Localization · G17</span>
      <h2>多语言派生</h2>
      <p style={{color: "var(--bx-amber)", fontSize: 13}}>
        无自动翻译：译文只能经桥接任务（prompt_only 待译清单）由外部翻译后回填，或在此人工回填；回填前一律标 pending，绝不用原文冒充译文。
      </p>
      <div style={{display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", margin: "12px 0"}}>
        <label style={{fontSize: 12, color: "var(--bx-muted)"}}>集数
          <input className="bx-input" type="number" min="1" style={{width: 80, marginLeft: 6}}
            value={episode} onChange={e => setEpisode(Number(e.target.value) || 1)} />
        </label>
        <label style={{fontSize: 12, color: "var(--bx-muted)"}}>目标语言
          <select className="bx-select" style={{marginLeft: 6}} value={lang} onChange={e => setLang(e.target.value)}>
            {Object.entries(LOCALIZE_LANGS).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <button className="bx-btn bx-btn-primary" onClick={derive}>派生该语言版本</button>
      </div>
      {msg && <p style={{fontSize: 13}}>{msg}</p>}
      {err && <p className="bx-error">{err}</p>}
      {items.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无派生版本。选择集数与目标语言后点「派生该语言版本」。</p>}
      {items.length > 0 && (
        <table className="bx-table">
          <thead><tr><th>原集</th><th>目标语言</th><th>状态</th><th>进度（已译/总数）</th><th>桥接任务</th><th>操作</th></tr></thead>
          <tbody>
            {items.map((it: any) => (
              <tr key={it.id}>
                <td>第{it.origin_episode}集</td>
                <td>{String(it.target_lang).toUpperCase()}</td>
                <td>{LOCALIZE_STATUS[it.status] || it.status}</td>
                <td>{it.translated_lines}/{it.total_lines}</td>
                <td>{it.bridge_job_id ? `#${it.bridge_job_id}` : "-"}</td>
                <td style={{display: "flex", gap: 6, flexWrap: "wrap"}}>
                  <button className="bx-btn" style={{padding: "4px 10px", fontSize: 12}}
                    onClick={() => viewLines(it.origin_episode, it.target_lang)}>台词清单 / 回填</button>
                  {it.status === "done"
                    ? <a className="bx-btn" style={{padding: "4px 10px", fontSize: 12}}
                        href={`/api/projects/${projectId}/episodes/${it.origin_episode}/localize/${it.target_lang}/subtitles`}>
                        下载目标语言字幕 SRT</a>
                    : <span style={{fontSize: 12, color: "var(--bx-muted)"}}>还差 {it.pending_lines} 条译文，字幕未就绪</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {lines && (
        <div style={{marginTop: 14}}>
          <p style={{fontSize: 13}}>台词清单：第 {lines.origin_episode} 集 → {String(lines.target_lang).toUpperCase()}
            ｜已译 {lines.translated_count}/{lines.total}｜状态 {LOCALIZE_STATUS[lines.status] || lines.status}</p>
          <table className="bx-table">
            <thead><tr><th>line_id</th><th>镜</th><th>原文</th><th>译文</th><th>状态</th></tr></thead>
            <tbody>
              {lines.items.map((ln: any) => (
                <tr key={ln.line_id}>
                  <td>{ln.line_id}</td><td>{ln.shot ?? "-"}</td>
                  <td>{ln.source_text}</td>
                  <td>{ln.translated_text ?? "（待回填）"}</td>
                  <td>{ln.status === "translated" ? "已译" : "pending 待译"}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <label style={{fontSize: 12, color: "var(--bx-muted)", display: "block", marginTop: 10}}>
            回填译文（粘贴 JSON：line_id + translated_text；空译文会被拒绝）
            <textarea className="bx-input" style={{width: "100%", minHeight: 120, marginTop: 4}}
              value={importText} onChange={e => setImportText(e.target.value)} />
          </label>
          <button className="bx-btn bx-btn-primary" style={{marginTop: 8}} onClick={importLines}>回填译文</button>
        </div>
      )}
    </section>
  );
}

// G7 角色参考图槽位：定妆照/三视图/表情/服装变体
const REF_SLOT_FIELDS: [string, string][] = [
  ["portrait", "定妆照 portrait"], ["three_view", "三视图 three_view"],
  ["expression", "表情 expression"], ["outfit", "服装变体 outfit"],
];

function CharSlotEditor({char, onSave}: {char: any; onSave: (c: any, slots: Record<string, string>) => void}) {
  const [slots, setSlots] = useState<Record<string, string>>(() => ({...(char.ref_slots || {})}));
  return (
    <div style={{marginTop: 8}}>
      <div style={{display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6}}>
        {REF_SLOT_FIELDS.map(([k, label]) => (
          <label key={k} style={{fontSize: 11, color: "var(--bx-muted)"}}>{label}
            <input className="bx-input" style={{width: "100%", marginTop: 2}} value={slots[k] || ""}
              onChange={e => setSlots({...slots, [k]: e.target.value})} />
          </label>
        ))}
      </div>
      <button className="bx-btn" style={{padding: "4px 10px", fontSize: 12, marginTop: 6}}
        onClick={() => onSave(char, slots)}>保存参考图槽位{char.locked ? "（需先解锁）" : ""}</button>
    </div>
  );
}

function App() {
  const [health, setHealth] = useState<any>(null);
  const [projects, setProjects] = useState<any[]>([]);
  const [projectId, setProjectId] = useState<number | null>(null);
  const [newTitle, setNewTitle] = useState("都市逆袭：隐藏大佬");
  const [newGenre, setNewGenre] = useState("都市逆袭");
  const [script, setScript] = useState<any>(null);
  const [characters, setCharacters] = useState<any[]>([]);
  const [charForm, setCharForm] = useState({name: "", appearance: "", costume: "", voice: "", reference_image: "", seed: ""});
  const [charSlots, setCharSlots] = useState<Record<string, string>>({portrait: "", three_view: "", expression: "", outfit: ""});
  const [charIsLibrary, setCharIsLibrary] = useState(false);
  const [libraryChars, setLibraryChars] = useState<any[]>([]);
  const [charRefs, setCharRefs] = useState<any[]>([]);
  const [scenes, setScenes] = useState<any[]>([]);
  const [propsList, setPropsList] = useState<any[]>([]);
  const [sceneForm, setSceneForm] = useState({name: "", description: "", ref_image: ""});
  const [propForm, setPropForm] = useState({name: "", description: "", ref_image: ""});
  const [assetMsg, setAssetMsg] = useState("");
  const [shots, setShots] = useState<any[]>([]);
  const [boardView, setBoardView] = useState<"cards" | "grid">("cards");
  const [jobs, setJobs] = useState<any[]>([]);
  const [costs, setCosts] = useState<any>(null);
  const [distItems, setDistItems] = useState<any[]>([]);
  const [distSummary, setDistSummary] = useState<any>(null);
  const [distForm, setDistForm] = useState({platform: "douyin", episode: "", stat_date: "", plays: "", revenue: "", ad_cost: ""});
  const [distMsg, setDistMsg] = useState("");
  const [exportInfo, setExportInfo] = useState<any>(null);
  const [projectStatus, setProjectStatus] = useState<any>(null);
  const [error, setError] = useState("");
  const currentProject = projects.find(p => p.id === projectId);

  const loadProjects = useCallback(async () => {
    const data = await api("/api/projects");
    setProjects(data.items);
  }, []);

  const loadProjectData = useCallback(async (pid: number) => {
    // 回载剧本+分镜：选已有项目后自动恢复，不必再点「生成剧本+分镜」
    // （此前 loadProjectData 唯独漏了这两块 state，是分镜不自动填充的根因）。
    // 接口失败/无数据时回落为空态，沿用既有友好文案口径，不抛原始错误。
    const epsData = await api(`/api/projects/${pid}/episodes`).catch(() => null);
    setScript(epsData && epsData.items && epsData.items.length
      ? {engine: epsData.engine, episodes: epsData.items, reloaded: true}
      : null);
    const boardData = await api(`/api/projects/${pid}/storyboard`).catch(() => null);
    setShots(boardData ? (boardData.shots || []) : []);
    const chars = await api(`/api/characters?project_id=${pid}`);
    setCharacters(chars.items);
    const jobData = await api(`/api/jobs?project_id=${pid}`);
    setJobs(jobData.items);
    const costData = await api(`/api/costs?project_id=${pid}`).catch(() => null);
    setCosts(costData);
    const statusData = await api(`/api/projects/${pid}/status`).catch(() => null);
    setProjectStatus(statusData);
    const distData = await api(`/api/distribution-stats?project_id=${pid}`).catch(() => null);
    setDistItems(distData ? distData.items : []);
    setDistSummary(distData ? distData.summary : null);
    const libData = await api(`/api/characters/library`).catch(() => null);
    setLibraryChars(libData ? libData.items : []);
    const refsData = await api(`/api/projects/${pid}/character-refs`).catch(() => null);
    setCharRefs(refsData ? refsData.items : []);
    const sceneData = await api(`/api/scenes?project_id=${pid}`).catch(() => null);
    setScenes(sceneData ? sceneData.items : []);
    const propData = await api(`/api/props?project_id=${pid}`).catch(() => null);
    setPropsList(propData ? propData.items : []);
  }, []);

  useEffect(() => {
    fetch("/health").then(r => r.json()).then(setHealth).catch(() => {});
    loadProjects().catch(() => {});
  }, [loadProjects]);

  useEffect(() => {
    if (projectId) loadProjectData(projectId).catch(e => setError(String(e.message || e)));
    else { setScript(null); setShots([]); }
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
      const ref_slots = Object.fromEntries(Object.entries(charSlots).filter(([, v]) => v));
      await api("/api/characters", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId, ...charForm, ref_slots, is_library: charIsLibrary,
          seed: charForm.seed === "" ? null : Number(charForm.seed),
        }),
      });
      setCharForm({name: "", appearance: "", costume: "", voice: "", reference_image: "", seed: ""});
      setCharSlots({portrait: "", three_view: "", expression: "", outfit: ""});
      setCharIsLibrary(false);
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function saveCharSlots(c: any, slots: Record<string, string>) {
    try {
      const ref_slots = Object.fromEntries(Object.entries(slots).filter(([, v]) => v));
      await api(`/api/characters/${c.id}`, {method: "PUT", body: JSON.stringify({ref_slots})});
      if (projectId) await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function refLibraryChar(characterId: number) {
    if (!projectId) return;
    try {
      const ref = await api(`/api/projects/${projectId}/character-refs`, {
        method: "POST", body: JSON.stringify({character_id: characterId})});
      setAssetMsg(ref.already_exists ? "该库角色已引用（锁定版本不变）" : `已引用库角色，锁定版本 v${ref.locked_version}`);
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function unrefLibraryChar(refId: number) {
    if (!projectId) return;
    try {
      await api(`/api/projects/${projectId}/character-refs/${refId}`, {method: "DELETE"});
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function extractAssets() {
    if (!projectId) return;
    try {
      const data = await api(`/api/projects/${projectId}/assets/extract`, {method: "POST"});
      setAssetMsg(`规则提取完成（engine=${data.engine}，非 LLM）：新增场景 ${data.scenes.created} 个、道具 ${data.props.created} 个，均为待确认（candidate）`);
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function addAsset(kind: "scenes" | "props") {
    if (!projectId) return;
    const form = kind === "scenes" ? sceneForm : propForm;
    if (!form.name) return;
    try {
      await api(`/api/${kind}`, {method: "POST", body: JSON.stringify({project_id: projectId, ...form})});
      if (kind === "scenes") setSceneForm({name: "", description: "", ref_image: ""});
      else setPropForm({name: "", description: "", ref_image: ""});
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function confirmAsset(kind: "scenes" | "props", id: number) {
    try {
      await api(`/api/${kind}/${id}/confirm`, {method: "POST"});
      if (projectId) await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function deleteAsset(kind: "scenes" | "props", id: number) {
    try {
      await api(`/api/${kind}/${id}`, {method: "DELETE"});
      if (projectId) await loadProjectData(projectId);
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
          scene_asset_id: s.scene_asset_id ?? null,
          prop_ids: s.prop_ids ?? [],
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

  async function addDistStat() {
    if (!projectId) return;
    try {
      await api("/api/distribution-stats", {
        method: "POST",
        body: JSON.stringify({
          project_id: projectId, platform: distForm.platform,
          episode: distForm.episode === "" ? null : Number(distForm.episode),
          stat_date: distForm.stat_date,
          plays: Number(distForm.plays || 0), revenue: Number(distForm.revenue || 0),
          ad_cost: Number(distForm.ad_cost || 0),
        }),
      });
      setDistMsg("已录入一条分发数据（人工回填）");
      await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function deleteDistStat(id: number) {
    try {
      await api(`/api/distribution-stats/${id}`, {method: "DELETE"});
      if (projectId) await loadProjectData(projectId);
    } catch (e: any) { setError(e.message); }
  }

  async function importDistCsv(file: File) {
    if (!projectId) return;
    try {
      const text = await file.text();
      const resp = await fetch(`/api/distribution-stats/import?project_id=${projectId}`, {
        method: "POST", headers: {"Content-Type": "text/csv"}, body: text,
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || `${resp.status}`);
      setDistMsg(`CSV 导入完成：成功 ${data.imported} 行，跳过 ${data.skipped} 行` +
        (data.skipped_details?.length
          ? `（${data.skipped_details.map((d: any) => `第${d.line}行：${d.reason}`).join("；")}）` : ""));
      await loadProjectData(projectId);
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

  const runningShotIds = useMemo(
    () => new Set(jobs.filter(j => RUNNING_STATUSES.includes(j.status)).map(j => j.shot_id)),
    [jobs],
  );

  return (
    <main className="bx-page">
      <header className="bx-hero">
        <span className="bx-kicker">AI Short Drama Studio</span>
        <h1 className="bx-title">AI短剧 · 短视频 · 漫剧工坊<small>v0.2 工作台</small></h1>
        <p className="bx-sub">从选题到成片的一条流水线，角色、分镜、成本全程可见。成片口径 720x1280 竖屏。</p>
        <p className="bx-status">后端：{health ? `ok · engine=${health.engine} · video=${health.video_provider} · db=${health.db}` : "未连接"}
          {health && health.engine === "rule" && <span className="warn">（rule 为模板降级，非真实 LLM）</span>}
        </p>
        {error && <p className="bx-error">错误：{error}</p>}
      </header>

      <nav className="bx-stepper" aria-label="生产流水线">
        {STEPS.map((s, i) => {
          const activeIdx = !projectId ? 0 : shots.length ? 3 : characters.length ? 2 : script ? 1 : 0;
          return (
            <React.Fragment key={s}>
              <span className={i === activeIdx ? "bx-step active" : "bx-step"}>
                <span className="bx-step-num">{String(i + 1).padStart(2, "0")}</span>{s}
                {i === activeIdx && <span className="bx-step-dot" />}
              </span>
              {i < STEPS.length - 1 && <span className="bx-step-arrow">→</span>}
            </React.Fragment>
          );
        })}
      </nav>

      {projectId && projectStatus && (
        <section className="bx-card" aria-label="阶段进度与降级状态">
          <span className="bx-card-kicker">Pipeline Status · G12</span>
          <h2>阶段进度</h2>
          {projectStatus.degraded_banner && (
            <p className="bx-badge" style={{display: "block", padding: "10px 14px", margin: "10px 0", whiteSpace: "normal"}}>
              {projectStatus.degraded_banner}
            </p>
          )}
          <nav className="bx-stepper" aria-label="项目流水线阶段" style={{margin: "10px 0"}}>
            {(projectStatus.stages || []).map((s: any, i: number) => (
              <React.Fragment key={s.key}>
                <span className={s.key === projectStatus.current_stage ? "bx-step active" : "bx-step"}
                  style={!s.available ? {opacity: 0.55} : undefined}>
                  <span className="bx-step-num">{String(i + 1).padStart(2, "0")}</span>{s.label}
                  {s.done && <span className="bx-badge bx-badge-green">✓ 完成</span>}
                  {!s.available && <span className="bx-badge bx-badge-gray">未开放</span>}
                  {s.key === projectStatus.current_stage && <span className="bx-step-dot" />}
                </span>
                {i < projectStatus.stages.length - 1 && <span className="bx-step-arrow">→</span>}
              </React.Fragment>
            ))}
          </nav>
          <p style={{fontSize: 14, color: "var(--bx-ink-2)", margin: 0}}>
            完成度：{projectStatus.completion.total_shots} 镜中 {projectStatus.completion.generated_shots} 镜已生成
            （{projectStatus.completion.percent}%）
            {projectStatus.current_stage === "complete" && <> · 全部阶段已完成</>}
          </p>
        </section>
      )}

      <section className="bx-card">
        <span className="bx-card-kicker">Projects</span>
        <h2>项目</h2>
        <div style={{display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginTop: 12}}>
          <input className="bx-input" value={newTitle} onChange={e => setNewTitle(e.target.value)} style={{width: 260}} />
          <input className="bx-input" value={newGenre} onChange={e => setNewGenre(e.target.value)} style={{width: 120}} />
          <button className="bx-btn bx-btn-primary" onClick={createProject}>新建项目</button>
          <select className="bx-select" value={projectId ?? ""} onChange={e => setProjectId(Number(e.target.value) || null)}>
            <option value="">选择已有项目</option>
            {projects.map(p => <option key={p.id} value={p.id}>#{p.id} {p.title}（{p.genre}）</option>)}
          </select>
          <button className="bx-btn" onClick={genScript} disabled={!projectId}>生成剧本+分镜</button>
        </div>
        {currentProject && <p style={{fontSize: 14}}>生产阶段：<b>{currentProject.production_stage === "full" ? "全量生产（full）" : "样片先行（sample，仅前3集可建生成任务）"}</b>
          <button className="bx-btn" style={{marginLeft: 8, padding: "6px 14px"}} onClick={() => switchStage(currentProject.production_stage === "full" ? "sample" : "full")}>
            切换为{currentProject.production_stage === "full" ? "样片" : "全量"}</button>
          <button className="bx-btn" style={{marginLeft: 8, padding: "6px 14px"}} onClick={exportEpisode}>导出整集（第1集，含分发包）</button>
        </p>}
        {exportInfo && <p style={{fontSize: 14}}>已导出：{exportInfo.export.file_path} · 时长 {exportInfo.probe.duration_sec}s · {exportInfo.probe.width}x{exportInfo.probe.height} · 配音 {exportInfo.export.audio_engine}
          {exportInfo.export.test_material_reuse && <span style={{color: "#b45309"}}>（含测试素材复用标注）</span>}
          {exportInfo.distribution && <> · 分发包：{exportInfo.distribution.dir}</>}
        </p>}
      </section>

      {projectId && (
        <section className="bx-card">
          <span className="bx-card-kicker">Characters</span>
          <h2>角色卡（锁定后描述自动注入每镜提示词）</h2>
          <div style={{display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10, margin: "14px 0 10px"}}>
            {(["name", "appearance", "costume", "voice", "reference_image", "seed"] as const).map(f => (
              <label key={f} style={{fontSize: 12, color: "var(--bx-muted)"}}>{f}
                <input className="bx-input" style={{width: "100%", marginTop: 4}} value={charForm[f]} onChange={e => setCharForm({...charForm, [f]: e.target.value})} />
              </label>
            ))}
            {REF_SLOT_FIELDS.map(([k, label]) => (
              <label key={k} style={{fontSize: 12, color: "var(--bx-muted)"}}>参考图·{label}
                <input className="bx-input" style={{width: "100%", marginTop: 4}} value={charSlots[k]}
                  onChange={e => setCharSlots({...charSlots, [k]: e.target.value})} />
              </label>
            ))}
          </div>
          <label style={{fontSize: 13, marginRight: 12}}>
            <input type="checkbox" checked={charIsLibrary} onChange={e => setCharIsLibrary(e.target.checked)} />
            {" "}标记为库角色（可被其他项目以锁定版本引用）
          </label>
          <button className="bx-btn bx-btn-primary" onClick={addCharacter}>添加角色卡</button>
          {characters.length > 0 && (
            <div className="bx-asset-grid">
              {characters.map(c => (
                <article key={c.id} className="bx-asset-card">
                  <div className="bx-asset-thumb">{c.reference_image ? c.reference_image : "参考图待上传"}</div>
                  <div className="bx-asset-name">{c.name}
                    {c.locked
                      ? <span className="bx-badge bx-badge-solid">已锁定</span>
                      : <span className="bx-badge bx-badge-outline">未锁定</span>}
                  </div>
                  <p className="bx-asset-meta">{c.appearance} · {c.costume}</p>
                  <p className="bx-asset-meta">音色 {c.voice || "-"}</p>
                  <div className="bx-chip-row">
                    <span className="bx-chip">v{c.version}</span>
                    {c.seed != null && <span className="bx-chip bx-chip-violet">seed {c.seed}</span>}
                    {c.reference_image && <span className="bx-chip">参考图已挂载</span>}
                    {c.is_library && <span className="bx-chip bx-chip-violet">库角色</span>}
                    {REF_SLOT_FIELDS.filter(([k]) => c.ref_slots && c.ref_slots[k]).map(([k, label]) => (
                      <span key={k} className="bx-chip">{label.split(" ")[0]} ✓</span>
                    ))}
                  </div>
                  <button className="bx-btn" style={{padding: "6px 14px", fontSize: 13}} onClick={() => toggleLock(c)}>{c.locked ? "已锁定（点击解锁）" : "未锁定（点击锁定）"}</button>
                  <CharSlotEditor char={c} onSave={saveCharSlots} />
                </article>
              ))}
            </div>
          )}
          {characters.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无角色卡。未锁定的角色卡不会注入分镜。</p>}
        </section>
      )}

      {projectId && (
        <section className="bx-card">
          <span className="bx-card-kicker">Character Library · G7</span>
          <h2>角色库（跨项目引用，锁定版本）</h2>
          <p style={{color: "var(--bx-muted)", fontSize: 13}}>引用后，库角色以引用当时的版本锁定注入本项目分镜；库角色后续改版不影响已引用项目。</p>
          {assetMsg && <p style={{fontSize: 13}}>{assetMsg}</p>}
          {libraryChars.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无库角色。在上方角色卡表单勾选「标记为库角色」添加。</p>}
          {libraryChars.length > 0 && (
            <div className="bx-asset-grid">
              {libraryChars.map(c => (
                <article key={c.id} className="bx-asset-card">
                  <div className="bx-asset-name">{c.name}<span className="bx-badge bx-badge-outline">v{c.version}</span></div>
                  <p className="bx-asset-meta">{c.appearance} · {c.costume}（来源项目 #{c.project_id}）</p>
                  <button className="bx-btn" style={{padding: "6px 14px", fontSize: 13}}
                    disabled={c.project_id === projectId}
                    onClick={() => refLibraryChar(c.id)}>
                    {c.project_id === projectId ? "本项目角色" : "引用到当前项目"}
                  </button>
                </article>
              ))}
            </div>
          )}
          <h3 style={{marginTop: 16}}>已引用到本项目</h3>
          {charRefs.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无引用。</p>}
          {charRefs.length > 0 && (
            <table className="bx-table">
              <thead><tr><th>角色</th><th>锁定版本</th><th>外观（锁定版）</th><th>操作</th></tr></thead>
              <tbody>
                {charRefs.map(r => (
                  <tr key={r.id}>
                    <td>{r.character ? r.character.name : `#${r.character_id}`}</td>
                    <td>v{r.locked_version}</td>
                    <td>{r.character ? r.character.appearance : "-"}</td>
                    <td><button className="bx-btn" style={{padding: "4px 10px", fontSize: 12}} onClick={() => unrefLibraryChar(r.id)}>解除引用</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {projectId && (
        <section className="bx-card">
          <span className="bx-card-kicker">Asset Library · G8</span>
          <h2>资产库（场景 / 道具）</h2>
          <p style={{color: "var(--bx-muted)", fontSize: 13}}>从剧本规则提取（engine=rule，非 LLM）的资产为待确认（candidate）；人工确认后，在分镜里引用才会把描述注入提示词。</p>
          <div style={{display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center"}}>
            <button className="bx-btn bx-btn-primary" onClick={extractAssets}>从剧本提取场景/道具（规则）</button>
            {assetMsg && <span style={{fontSize: 13}}>{assetMsg}</span>}
          </div>
          <div style={{display: "grid", gridTemplateColumns: "1fr 1fr", gap: 16, marginTop: 14}}>
            <div>
              <h3>场景资产</h3>
              <div style={{display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, margin: "8px 0"}}>
                {(["name", "description", "ref_image"] as const).map(f => (
                  <label key={f} style={{fontSize: 12, color: "var(--bx-muted)"}}>{f}
                    <input className="bx-input" style={{width: "100%", marginTop: 4}} value={sceneForm[f]}
                      onChange={e => setSceneForm({...sceneForm, [f]: e.target.value})} />
                  </label>
                ))}
              </div>
              <button className="bx-btn" onClick={() => addAsset("scenes")}>手动添加场景</button>
              {scenes.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无场景资产。</p>}
              {scenes.map(s => (
                <div key={s.id} style={{display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 8}}>
                  <b>{s.name}</b>
                  {s.status === "confirmed"
                    ? <span className="bx-badge bx-badge-green">已确认</span>
                    : <span className="bx-badge bx-badge-gray">待确认</span>}
                  <span style={{fontSize: 12, color: "var(--bx-muted)"}}>{s.description}</span>
                  {s.status !== "confirmed" && <button className="bx-btn" style={{padding: "4px 10px", fontSize: 12}} onClick={() => confirmAsset("scenes", s.id)}>确认</button>}
                  <button className="bx-btn" style={{padding: "4px 10px", fontSize: 12}} onClick={() => deleteAsset("scenes", s.id)}>删除</button>
                </div>
              ))}
            </div>
            <div>
              <h3>道具资产</h3>
              <div style={{display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 8, margin: "8px 0"}}>
                {(["name", "description", "ref_image"] as const).map(f => (
                  <label key={f} style={{fontSize: 12, color: "var(--bx-muted)"}}>{f}
                    <input className="bx-input" style={{width: "100%", marginTop: 4}} value={propForm[f]}
                      onChange={e => setPropForm({...propForm, [f]: e.target.value})} />
                  </label>
                ))}
              </div>
              <button className="bx-btn" onClick={() => addAsset("props")}>手动添加道具</button>
              {propsList.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无道具资产。</p>}
              {propsList.map(p => (
                <div key={p.id} style={{display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 8}}>
                  <b>{p.name}</b>
                  {p.status === "confirmed"
                    ? <span className="bx-badge bx-badge-green">已确认</span>
                    : <span className="bx-badge bx-badge-gray">待确认</span>}
                  <span style={{fontSize: 12, color: "var(--bx-muted)"}}>{p.description}</span>
                  {p.status !== "confirmed" && <button className="bx-btn" style={{padding: "4px 10px", fontSize: 12}} onClick={() => confirmAsset("props", p.id)}>确认</button>}
                  <button className="bx-btn" style={{padding: "4px 10px", fontSize: 12}} onClick={() => deleteAsset("props", p.id)}>删除</button>
                </div>
              ))}
            </div>
          </div>
        </section>
      )}

      {script && (
        <section className="bx-card">
          <span className="bx-card-kicker">Script</span>
          <h2>剧本 <span className="bx-badge">engine={script.engine} · AI生成</span></h2>
          {script.note && <p style={{color: "var(--bx-amber)"}}>{script.note}</p>}
          {script.episodes.map((e: any) => (
            <div key={e.episode} style={{marginBottom: 8}}>
              <b>第{e.episode}集</b> 钩子：{e.hook}｜冲突：{e.conflict}｜反转：{e.twist}｜结尾钩子：{e.ending_hook}
            </div>
          ))}
        </section>
      )}

      {projectId && <LocalizedPanel projectId={projectId} />}

      {shots.length > 0 && (
        <section className="bx-card">
          <span className="bx-card-kicker">Storyboard</span>
          <h2>分镜表（行内可编辑，违规标红）</h2>
          <p style={{color: "var(--bx-ink-2)"}}>总时长 {totals.duration}s · 预计成本 草稿480p {totals.draft} credits / 成片720p {totals.final} credits（本地预估费率）</p>
          <div style={{display: "flex", gap: 8, margin: "10px 0 4px"}} role="tablist" aria-label="分镜视图切换">
            <button className={boardView === "cards" ? "bx-btn bx-btn-primary" : "bx-btn"}
              style={{padding: "6px 14px", fontSize: 13}} onClick={() => setBoardView("cards")}>卡片流</button>
            <button className={boardView === "grid" ? "bx-btn bx-btn-primary" : "bx-btn"}
              style={{padding: "6px 14px", fontSize: 13}} onClick={() => setBoardView("grid")}>格视图</button>
          </div>
          {boardView === "grid" && <StoryboardGrid projectId={projectId} shots={shots} />}
          {boardView === "cards" && (
          <div className="bx-shot-list">
            {shots.map(s => {
              const v = validateShot(s);
              const generating = s.id != null && runningShotIds.has(s.id);
              return (
                <article key={s.id ?? s.shot} className={`bx-shot-card${v.length ? " invalid" : ""}${generating ? " generating" : ""}`}>
                  <div className="bx-shot-head">
                    <span className="bx-shot-num">镜 {s.shot}</span>
                    <span className="bx-chip">9:16 竖屏</span>
                    <span className="bx-chip">{s.resolution || "720x1280"}</span>
                    <span className="bx-chip">{s.scale}</span>
                    <span className="bx-chip bx-chip-violet">草稿预估 {Math.round(Number(s.duration_sec || 0) * RATES.draft_480p.credits_per_sec)} credits</span>
                    <span className="bx-chip">{s.tail_frame_ref ? `尾帧→${s.tail_frame_ref}` : "无尾帧衔接"}</span>
                    {generating && <span className="bx-badge bx-badge-violet">生成中</span>}
                  </div>
                  {generating && <div className="bx-shot-thumb">本镜生成中 · 骨架占位</div>}
                  <div className="bx-shot-fields">
                    <label>时长s
                      <input className="bx-input" type="number" value={s.duration_sec}
                        onChange={e => setShots(prev => prev.map(x => x === s ? {...x, duration_sec: e.target.value} : x))} />
                    </label>
                    <label>运镜
                      <input className="bx-input" value={s.camera}
                        onChange={e => setShots(prev => prev.map(x => x === s ? {...x, camera: e.target.value} : x))} />
                    </label>
                    <label>动作
                      <input className="bx-input" value={s.action}
                        onChange={e => setShots(prev => prev.map(x => x === s ? {...x, action: e.target.value} : x))} />
                    </label>
                    <label>台词
                      <input className="bx-input" value={s.dialogue}
                        onChange={e => setShots(prev => prev.map(x => x === s ? {...x, dialogue: e.target.value} : x))} />
                    </label>
                    <label>场景资产（已确认才注入）
                      <select className="bx-select" value={s.scene_asset_id ?? ""}
                        onChange={e => setShots(prev => prev.map(x => x === s ? {...x, scene_asset_id: e.target.value === "" ? null : Number(e.target.value)} : x))}>
                        <option value="">不引用</option>
                        {scenes.map((a: any) => <option key={a.id} value={a.id}>{a.name}（{a.status === "confirmed" ? "已确认" : "待确认"}）</option>)}
                      </select>
                    </label>
                    <label>道具资产（已确认才注入，可多选）
                      <select className="bx-select" multiple value={(s.prop_ids || []).map(String)}
                        onChange={e => setShots(prev => prev.map(x => x === s ? {...x, prop_ids: Array.from(e.target.selectedOptions).map(o => Number(o.value))} : x))}>
                        {propsList.map((a: any) => <option key={a.id} value={a.id}>{a.name}（{a.status === "confirmed" ? "已确认" : "待确认"}）</option>)}
                      </select>
                    </label>
                  </div>
                  {s.ref_slot && <p style={{fontSize: 12, color: "var(--bx-muted)", margin: "6px 0 0"}}>参考图槽位（按景别）：{s.ref_slot}{s.ref_slots && <> · {JSON.stringify(s.ref_slots)}</>}</p>}
                  {s.prompt && <p style={{fontSize: 12, color: "var(--bx-muted)", margin: "10px 0 0"}}>提示词：{s.prompt}</p>}
                  {v.length > 0 && <div className="bx-violation">{v.join("；")}</div>}
                  <div className="bx-shot-actions">
                    <button className="bx-btn" onClick={() => saveShot(s)}>保存</button>
                    <button className="bx-btn bx-btn-primary" onClick={() => createJob(s)}>生成本镜 · 预估 {Math.round(Number(s.duration_sec || 0) * RATES.draft_480p.credits_per_sec)} credits</button>
                  </div>
                </article>
              );
            })}
          </div>
          )}
        </section>
      )}

      {projectId && <ScreeningRoom projectId={projectId} />}

      {projectId && (
        <section className="bx-card">
          <span className="bx-card-kicker">Jobs & Costs</span>
          <h2>任务与成本</h2>
          {costs && (
            <>
              <div className="bx-stat-grid">
                <div className="bx-stat-card">
                  <div className="bx-stat-label">总成本 Total</div>
                  <div className="bx-stat-num violet">{costs.totals.grand_total}<em>credits</em></div>
                  <div className="bx-stat-sub">账本（后端落库）合计</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">草稿 480p</div>
                  <div className="bx-stat-num">{costs.totals.draft_480p}<em>credits</em></div>
                  <div className="bx-stat-sub">草稿档预估</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">成片 720p</div>
                  <div className="bx-stat-num">{costs.totals.final_720p}<em>credits</em></div>
                  <div className="bx-stat-sub">成片档预估</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">废片率 Waste</div>
                  <div className="bx-stat-num red">{costs.waste_rate != null ? `${Math.round(costs.waste_rate * 100)}%` : "-"}</div>
                  <div className="bx-stat-sub">{costs.waste_rate != null ? `失败 ${costs.attempts.failed}/${costs.attempts.total} 次` : ""}</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">成品分钟成本 / Min</div>
                  <div className="bx-stat-num">{costs.cost_per_finished_minute_incl_waste ?? "暂无成片"}</div>
                  <div className="bx-stat-sub">含废片摊销</div>
                </div>
              </div>
            </>
          )}
          {jobs.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无生成任务。在分镜表点「建任务」创建。</p>}
          {jobs.length > 0 && (
            <div className="bx-job-list">
              {jobs.map(j => {
                const badge = jobBadge(j.status);
                const running = RUNNING_STATUSES.includes(j.status);
                return (
                  <div key={j.id} className={`bx-job-card${running ? " running" : ""}`} style={{flexDirection: "column", alignItems: "stretch"}}>
                    <div style={{display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap"}}>
                      <span className="bx-job-title">任务#{j.id} 镜{j.shot_id ?? "-"}</span>
                      <span className={badge.cls}>{badge.label}</span>
                      <span className="bx-chip">{j.tier}</span>
                      <span className="bx-chip">provider={j.provider}</span>
                      <span style={{fontSize: 13, color: "var(--bx-ink-2)"}}>状态 {j.status} · 审批 {j.approval}{j.unit_estimate != null && <> · 预估 {j.unit_estimate} credits</>}</span>
                      {j.status === "pending_approval" && (
                        <span className="bx-job-actions">
                          <button className="bx-btn bx-btn-primary" onClick={() => approveJob(j, true)}>批准</button>
                          <button className="bx-btn" onClick={() => approveJob(j, false)}>拒绝</button>
                        </span>
                      )}
                    </div>
                    {j.note && <div className="bx-job-note">{j.note}</div>}
                    {running && (
                      <>
                        <div className="bx-progress"><div className="bx-progress-bar" /></div>
                        <div className="bx-skeleton" style={{width: "62%"}} />
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          {costs && costs.items && costs.items.length > 0 && (
            <table className="bx-table">
              <thead><tr><th>账本明细</th><th>模型</th><th>档位</th><th>分辨率</th><th>时长s</th><th>预估 credits</th><th>实际 credits</th><th>偏差 %</th></tr></thead>
              <tbody>
                {costs.items.map((it: any) => (
                  <tr key={it.id}>
                    <td>#{it.id} · 镜{it.shot_id ?? "-"}</td>
                    <td>{it.model}</td>
                    <td>{it.tier}</td>
                    <td>{it.resolution}</td>
                    <td>{it.duration_sec}</td>
                    <td>{it.estimated ?? it.estimated_credits}</td>
                    <td>{(it.actual_or_null ?? it.actual_credits) != null ? (it.actual_or_null ?? it.actual_credits) : "未回填"}</td>
                    <td>{it.variance_pct != null ? `${it.variance_pct}%` : "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {costs && costs.takes && <p style={{fontSize: 12, color: "var(--bx-muted)"}}>Take 统计：总 {costs.takes.totals.total_takes} · 已选定 {costs.takes.totals.selected} · 废弃 {costs.takes.totals.discarded} · 废弃率 {Math.round((costs.takes.totals.discard_rate ?? 0) * 100)}%{costs.actual_summary && <> · 实际回填 {costs.actual_summary.actual_coverage}（折算值非真实账单）</>}</p>}
          {costs && <p style={{fontSize: 12, color: "var(--bx-muted)"}}>{costs.note}</p>}
        </section>
      )}

      <PricingPanel />
      {projectId && (
        <section className="bx-card">
          <span className="bx-card-kicker">Distribution · Manual Backfill</span>
          <h2>分发数据（人工回填）</h2>
          <p style={{color: "var(--bx-amber)", fontSize: 14}}>
            人工回填数据，非平台自动抓取（data_origin: manual_backfill）。请把各平台后台看到的播放/收入/投放成本手工录入或用 CSV 导入，本系统不会自动抓取平台数据。
          </p>
          {distSummary && (
            <>
              <div className="bx-stat-grid">
                <div className="bx-stat-card">
                  <div className="bx-stat-label">总播放 Total Plays</div>
                  <div className="bx-stat-num violet">{distSummary.total_plays}</div>
                  <div className="bx-stat-sub">人工回填汇总</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">总收入 Revenue</div>
                  <div className="bx-stat-num">{distSummary.total_revenue}</div>
                  <div className="bx-stat-sub">货币口径（人工回填）</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">总投放成本 Ad Cost</div>
                  <div className="bx-stat-num">{distSummary.total_ad_cost}</div>
                  <div className="bx-stat-sub">货币口径（人工回填）</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">ROI</div>
                  <div className="bx-stat-num">{distSummary.roi != null ? distSummary.roi : "暂无投放成本，无法计算"}</div>
                  <div className="bx-stat-sub">{distSummary.roi_note}</div>
                </div>
                <div className="bx-stat-card">
                  <div className="bx-stat-label">生产成本（对照）</div>
                  <div className="bx-stat-num">{distSummary.cost_credits}<em>credits</em></div>
                  <div className="bx-stat-sub">账本预估总额，仅并列展示</div>
                </div>
              </div>
              <p style={{fontSize: 12, color: "var(--bx-muted)"}}>{distSummary.cost_note}</p>
              {distSummary.by_episode?.length > 0 && (
                <p style={{fontSize: 13}}>按集小计：{distSummary.by_episode.map((g: any) => (
                  <span key={String(g.episode)} style={{marginRight: 12}}>
                    {g.episode == null ? "全剧" : `第${g.episode}集`}：播放 {g.total_plays} · 收入 {g.total_revenue} · 投放 {g.total_ad_cost} · ROI {g.roi != null ? g.roi : "无法计算"}
                  </span>
                ))}</p>
              )}
            </>
          )}
          <div style={{display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 10, margin: "14px 0 10px"}}>
            <label style={{fontSize: 12, color: "var(--bx-muted)"}}>平台 platform
              <input className="bx-input" style={{width: "100%", marginTop: 4}} value={distForm.platform} onChange={e => setDistForm({...distForm, platform: e.target.value})} />
            </label>
            <label style={{fontSize: 12, color: "var(--bx-muted)"}}>集数 episode（空=全剧）
              <input className="bx-input" type="number" min="1" style={{width: "100%", marginTop: 4}} value={distForm.episode} onChange={e => setDistForm({...distForm, episode: e.target.value})} />
            </label>
            <label style={{fontSize: 12, color: "var(--bx-muted)"}}>日期 stat_date
              <input className="bx-input" type="date" style={{width: "100%", marginTop: 4}} value={distForm.stat_date} onChange={e => setDistForm({...distForm, stat_date: e.target.value})} />
            </label>
            <label style={{fontSize: 12, color: "var(--bx-muted)"}}>播放量 plays
              <input className="bx-input" type="number" min="0" style={{width: "100%", marginTop: 4}} value={distForm.plays} onChange={e => setDistForm({...distForm, plays: e.target.value})} />
            </label>
            <label style={{fontSize: 12, color: "var(--bx-muted)"}}>收入 revenue
              <input className="bx-input" type="number" min="0" step="0.01" style={{width: "100%", marginTop: 4}} value={distForm.revenue} onChange={e => setDistForm({...distForm, revenue: e.target.value})} />
            </label>
            <label style={{fontSize: 12, color: "var(--bx-muted)"}}>投放成本 ad_cost
              <input className="bx-input" type="number" min="0" step="0.01" style={{width: "100%", marginTop: 4}} value={distForm.ad_cost} onChange={e => setDistForm({...distForm, ad_cost: e.target.value})} />
            </label>
          </div>
          <div style={{display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center"}}>
            <button className="bx-btn bx-btn-primary" onClick={addDistStat}>录入一条</button>
            <label className="bx-btn" style={{cursor: "pointer"}}>CSV 导入
              <input type="file" accept=".csv,text/csv" style={{display: "none"}}
                onChange={e => { const f = e.target.files?.[0]; if (f) importDistCsv(f); e.target.value = ""; }} />
            </label>
            <span style={{fontSize: 12, color: "var(--bx-muted)"}}>CSV 格式（text/csv 原始 body）：表头 platform,episode,stat_date,plays,revenue,ad_cost，episode 可空=全剧；坏行会返回明细，不会静默吞。</span>
          </div>
          {distMsg && <p style={{fontSize: 13}}>{distMsg}</p>}
          {distItems.length === 0 && <p style={{color: "var(--bx-muted)"}}>暂无回填记录。</p>}
          {distItems.length > 0 && (
            <table className="bx-table">
              <thead><tr><th>平台</th><th>集数</th><th>日期</th><th>播放</th><th>收入</th><th>投放成本</th><th>来源</th><th>操作</th></tr></thead>
              <tbody>
                {distItems.map((it: any) => (
                  <tr key={it.id}>
                    <td>{it.platform}</td>
                    <td>{it.episode == null ? "全剧" : `第${it.episode}集`}</td>
                    <td>{it.stat_date}</td>
                    <td>{it.plays}</td>
                    <td>{it.revenue}</td>
                    <td>{it.ad_cost}</td>
                    <td>{it.source === "csv_import" ? "CSV导入" : "人工录入"}</td>
                    <td><button className="bx-btn" style={{padding: "4px 10px", fontSize: 12}} onClick={() => deleteDistStat(it.id)}>删除</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<React.StrictMode><App /></React.StrictMode>);
