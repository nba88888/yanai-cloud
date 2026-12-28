'use client';

import { useState } from "react";
import { Bot, BrainCircuit, ChevronDown, FolderOpen, History, Paperclip, Plus, Send, Settings2, Sparkles } from "lucide-react";

export default function Home() {
  const [prompt, setPrompt] = useState("");
  const [model, setModel] = useState("自动选择模型");
  const [messages, setMessages] = useState<{role:string; content:string}[]>([]);

  function sendMessage() {
    const value = prompt.trim();
    if (!value) return;
    setMessages((old) => [...old, { role: "user", content: value }]);
    setPrompt("");
  }

  return (
    <main className="shell">
      <aside className="sidebar">
        <div className="brand"><div className="brandIcon"><BrainCircuit size={22}/></div><div><b>盐AI</b><small>YAN AI WORKSPACE</small></div></div>
        <button className="newChat"><Plus size={17}/><span>新建对话</span></button>
        <div className="sideLabel">工作空间</div>
        <div className="sideItem active"><Sparkles size={16}/><span>AI 助手</span></div>
        <div className="sideItem"><FolderOpen size={16}/><span>文件与知识库</span></div>
        <div className="sideItem"><History size={16}/><span>长期记忆</span></div>
        <div className="sideItem"><Bot size={16}/><span>智能体</span></div>
        <div className="sideBottom"><Settings2 size={17}/><span>设置与账号</span></div>
      </aside>
      <section className="main">
        <header className="topbar"><div><span className="onlineDot"/> 云端工作台</div><button className="profile">访客账号</button></header>
        <div className="content">
          {messages.length === 0 ? <div className="welcome">
            <div className="spark"><Sparkles size={24}/></div>
            <h1>让全球 AI，成为你的工作伙伴。</h1>
            <p>一个入口，连接多种顶尖模型。你的项目、知识与长期记忆，都在这里。</p>
            <div className="featureGrid">
              <div><b>多模型协作</b><span>按任务选择合适的 AI</span></div>
              <div><b>长期记忆</b><span>跨对话保存项目上下文</span></div>
              <div><b>专业工作台</b><span>编程、研究与文件分析</span></div>
            </div>
          </div> : <div className="messages">{messages.map((m,i)=><div className={`message ${m.role}`} key={i}><b>{m.role === "user" ? "你" : "盐AI"}</b><p>{m.content}</p></div>)}</div>}
          <div className="composerWrap">
            <div className="modelRow"><button className="modelSelect"><Sparkles size={15}/>{model}<ChevronDown size={14}/></button><span className="safeLabel">免费优先 · 收费前确认</span></div>
            <div className="composer"><textarea value={prompt} onChange={e=>setPrompt(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();sendMessage();}}} placeholder="向盐AI提问，或描述你要完成的工作……"/><div className="composerActions"><button className="iconButton" aria-label="上传文件"><Paperclip size={18}/></button><button className="sendButton" onClick={sendMessage} aria-label="发送"><Send size={17}/></button></div></div>
            <div className="disclaimer">盐AI当前为开发预览版。真实模型调用、账号和云端记忆尚未接通。</div>
          </div>
        </div>
      </section>
    </main>
  );
}
