import React, {useEffect, useState} from "react";
import {createRoot} from "react-dom/client";

const steps = ["选题", "剧本", "分镜", "生图", "生视频", "配音", "字幕", "成片"];

function App() {
  const [health, setHealth] = useState<any>(null);
  const [title, setTitle] = useState("都市逆袭：隐藏大佬");
  const [script, setScript] = useState<any>(null);
  const [board, setBoard] = useState<any>(null);
  useEffect(() => { fetch("/health").then(r => r.json()).then(setHealth).catch(() => {}); }, []);
  async function gen() {
    const body = JSON.stringify({title, episodes: 3});
    const h = {"Content-Type": "application/json"};
    setScript(await (await fetch("/api/scripts/generate", {method: "POST", headers: h, body})).json());
    setBoard(await (await fetch("/api/storyboards", {method: "POST", headers: h, body})).json());
  }
  return (
    <main style={{fontFamily: "system-ui", background: "#fff", color: "#111", padding: 24, maxWidth: 960, margin: "0 auto"}}>
      <h1>AI短剧 · 短视频 · 漫剧工坊</h1>
      <p>流水线：{steps.join(" → ")}</p>
      <p>后端：{health ? `ok · engine=${health.engine} · video=${health.video_provider}` : "未连接"}</p>
      <input value={title} onChange={e => setTitle(e.target.value)} style={{padding: 8, width: 320}} />
      <button onClick={gen} style={{marginLeft: 8, padding: "8px 16px"}}>生成剧本+分镜</button>
      {script && <section><h2>剧本（engine={script.engine}，AI生成）</h2>
        {script.episodes.map((e: any) => <div key={e.episode}><b>第{e.episode}集</b> {e.hook} / {e.twist} / {e.ending_hook}</div>)}</section>}
      {board && <section><h2>分镜（总时长 {board.total_duration_sec}s）</h2>
        {board.shots.map((s: any) => <div key={s.shot}>镜{s.shot} {s.scale} {s.duration_sec}s：{s.prompt} 台词「{s.dialogue}」</div>)}</section>}
    </main>
  );
}
createRoot(document.getElementById("root")!).render(<React.StrictMode><App /></React.StrictMode>);
