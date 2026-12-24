import React, { useState } from 'react';

interface RemoteButtonInfo {
  id: string;
  name: string;
  tag?: string;
  detail: string;
}

const REMOTE_BUTTONS: Record<string, RemoteButtonInfo> = {
  power: {
    id: 'power',
    name: 'Power 电源键',
    tag: '支持 IR 红外学习',
    detail: '短按开关机；长按 3 秒指示灯快闪后常亮，进入红外学习模式。Power + DEL 长按 5 秒恢复出厂设置。',
  },
  mute: {
    id: 'mute',
    name: 'Mute 静音键',
    tag: '支持 IR 红外学习',
    detail: '短按静音 / 取消静音；长按 3 秒可学习原电视遥控器的静音按键。',
  },
  mic: {
    id: 'mic',
    name: 'Mic 麦克风孔 & 指示灯',
    detail: '高保真语音收音孔与工作状态灯；电池低于 2V 时红灯慢闪提示更换 AAA 电池。',
  },
  mouse: {
    id: 'mouse',
    name: 'Mouse 飞鼠开关键',
    detail: '开启或关闭 6 轴陀螺仪空中鼠标；挥动遥控器即可控制屏幕光标移动。',
  },
  pgup: {
    id: 'pgup',
    name: 'Pg+ 上一页',
    detail: '向上翻页 / 频道切换。',
  },
  pgdn: {
    id: 'pgdn',
    name: 'Pg- 下一页',
    detail: '向下翻页 / 频道切换。',
  },
  dpad: {
    id: 'dpad',
    name: '方向环 (上 / 下 / 左 / 右)',
    detail: '菜单上下左右导航。',
  },
  ok: {
    id: 'ok',
    name: 'OK 确认键 (鼠标左键)',
    tag: '蓝牙配对 / 调速组合键',
    detail: '确认选择或飞鼠模式下作左键；同时长按 OK + Return 进入蓝牙 5.0 配对；按住 OK + Volume +/- 可调节飞鼠光标速度。',
  },
  return: {
    id: 'return',
    name: 'Return 返回键 (鼠标右键)',
    detail: '返回上一级菜单，或在飞鼠模式下作鼠标右键；与 OK 组合长按清除蓝牙旧配对。',
  },
  home: {
    id: 'home',
    name: 'Home 主页键',
    detail: '一键返回设备主屏幕。',
  },
  volminus: {
    id: 'volminus',
    name: 'Volume − 音量减',
    detail: '降低设备音量；按住 OK 时点击此键可减慢飞鼠光标移动速度。',
  },
  voice: {
    id: 'voice',
    name: 'Google 语音助手 / Mic 键',
    detail: '按下激活语音输入通道（蓝牙 5.0 语音主要支持 Android TV 设备）。',
  },
  volplus: {
    id: 'volplus',
    name: 'Volume + 音量加',
    detail: '提高设备音量；按住 OK 时点击此键可加快飞鼠光标移动速度。',
  },
  media: {
    id: 'media',
    name: '媒体控制 (上一曲 / 播放暂停 / 下一曲)',
    detail: '控制视频或音乐播放进度与曲目切换。',
  },
  numpad: {
    id: 'numpad',
    name: '数字键盘 1–9 / 0',
    detail: '输入数字频道号、密码或文本数字。',
  },
  del: {
    id: 'del',
    name: 'DEL 退格删除键',
    detail: '删除输入字符；与 Power 同时长按 5 秒将遥控器恢复出厂设置。',
  },
  menu: {
    id: 'menu',
    name: 'Menu 菜单 / 背光开关键',
    tag: '长按 3 秒开关背光',
    detail: '位于 0 键右侧；长按约 3 秒开启或关闭按键背光（每次唤醒亮起约 5 秒）。',
  },
};

export function G20SButtonMapDiagram() {
  const [selected, setSelected] = useState<string>('ok');
  const active = REMOTE_BUTTONS[selected] ?? REMOTE_BUTTONS.ok;

  const btnStyle = (id: string, baseFill = '#1b2430') => ({
    fill: selected === id ? '#1c3b3d' : baseFill,
    stroke: selected === id ? '#5eead4' : '#475569',
    strokeWidth: selected === id ? 1.8 : 1.2,
    className: 'cursor-pointer transition-colors',
  });

  return (
    <div className="rounded-xl border border-[#263141] bg-[#121821] p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 mb-4 border-b border-[#263141]">
        <span className="text-xs font-mono tracking-wider text-[#5eead4]">
          交互式遥控器全按键分布与尺寸图 · 点击任意按键查看详细说明
        </span>
        <span className="text-xs font-mono tabular-nums text-[#9aa9bb]">160 × 42 × 18 mm · 55 g</span>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-center">
        <div className="lg:col-span-6">
          <svg viewBox="0 0 360 390" className="w-full max-w-[360px] mx-auto h-auto select-none" role="img" aria-label="G20S PRO BT 按键布局图">
            <rect x="0" y="0" width="360" height="390" rx="10" fill="#0d1117" />

            {/* Dimension guides */}
            <line x1="255" y1="24" x2="255" y2="352" stroke="#475569" strokeWidth="1" />
            <line x1="248" y1="24" x2="262" y2="24" stroke="#475569" strokeWidth="1" />
            <line x1="248" y1="352" x2="262" y2="352" stroke="#475569" strokeWidth="1" />
            <rect x="234" y="176" width="44" height="18" rx="3" fill="#0d1117" />
            <text x="256" y="189" fill="#9aa9bb" fontSize="10" fontFamily="JetBrains Mono, monospace" textAnchor="middle">160mm</text>

            <line x1="108" y1="368" x2="212" y2="368" stroke="#475569" strokeWidth="1" />
            <text x="160" y="382" fill="#9aa9bb" fontSize="10" fontFamily="JetBrains Mono, monospace" textAnchor="middle">42mm · 厚度 18mm</text>

            {/* Remote body */}
            <rect x="108" y="24" width="104" height="328" rx="16" fill="#151b24" stroke="#475569" strokeWidth="2" />

            {/* Mic & LED */}
            <g onClick={() => setSelected('mic')} className="cursor-pointer">
              <circle cx="160" cy="36" r="2.2" fill="#9aa9bb" />
              <circle cx="160" cy="46" r="3.5" fill={selected === 'mic' ? '#5eead4' : '#818cf8'} />
            </g>

            {/* Power & Mute */}
            <g onClick={() => setSelected('power')}>
              <circle cx="131" cy="44" r="10" {...btnStyle('power')} />
              <text x="131" y="48" fill="#f87171" fontSize="9.5" fontWeight="700" textAnchor="middle">⏻</text>
            </g>
            <g onClick={() => setSelected('mute')}>
              <circle cx="189" cy="44" r="10" {...btnStyle('mute')} />
              <text x="189" y="47" fill="#e6edf3" fontSize="8" fontFamily="JetBrains Mono, monospace" textAnchor="middle">🔇</text>
            </g>

            {/* Pg+ Mouse Pg- */}
            <g onClick={() => setSelected('pgup')}>
              <circle cx="131" cy="70" r="10" {...btnStyle('pgup')} />
              <text x="131" y="73" fill="#e6edf3" fontSize="7.5" fontFamily="JetBrains Mono, monospace" textAnchor="middle">Pg+</text>
            </g>
            <g onClick={() => setSelected('mouse')}>
              <circle cx="160" cy="70" r="10" {...btnStyle('mouse')} />
              <text x="160" y="73" fill="#5eead4" fontSize="7.5" fontFamily="JetBrains Mono, monospace" textAnchor="middle">🖱</text>
            </g>
            <g onClick={() => setSelected('pgdn')}>
              <circle cx="189" cy="70" r="10" {...btnStyle('pgdn')} />
              <text x="189" y="73" fill="#e6edf3" fontSize="7.5" fontFamily="JetBrains Mono, monospace" textAnchor="middle">Pg-</text>
            </g>

            {/* D-Pad ring */}
            <g onClick={() => setSelected('dpad')}>
              <circle cx="160" cy="120" r="34" {...btnStyle('dpad', '#121821')} />
              <text x="160" y="96" fill="#9aa9bb" fontSize="9" textAnchor="middle">▲</text>
              <text x="160" y="149" fill="#9aa9bb" fontSize="9" textAnchor="middle">▼</text>
              <text x="135" y="123" fill="#9aa9bb" fontSize="9" textAnchor="middle">◀</text>
              <text x="185" y="123" fill="#9aa9bb" fontSize="9" textAnchor="middle">▶</text>
            </g>
            {/* OK Center */}
            <g onClick={() => setSelected('ok')}>
              <circle cx="160" cy="120" r="15" {...btnStyle('ok', '#171e28')} />
              <text x="160" y="124" fill="#5eead4" fontSize="10" fontWeight="700" fontFamily="JetBrains Mono, monospace" textAnchor="middle">OK</text>
            </g>

            {/* Return & Home */}
            <g onClick={() => setSelected('return')}>
              <rect x="122" y="160" width="32" height="18" rx="6" {...btnStyle('return')} />
              <text x="138" y="172" fill="#e6edf3" fontSize="9" textAnchor="middle">↩</text>
            </g>
            <g onClick={() => setSelected('home')}>
              <rect x="166" y="160" width="32" height="18" rx="6" {...btnStyle('home')} />
              <text x="182" y="172" fill="#e6edf3" fontSize="9" textAnchor="middle">⌂</text>
            </g>

            {/* Vol- Voice Vol+ */}
            <g onClick={() => setSelected('volminus')}>
              <circle cx="131" cy="196" r="10" {...btnStyle('volminus')} />
              <text x="131" y="199" fill="#e6edf3" fontSize="8" fontFamily="JetBrains Mono, monospace" textAnchor="middle">V-</text>
            </g>
            <g onClick={() => setSelected('voice')}>
              <circle cx="160" cy="196" r="11" {...btnStyle('voice')} />
              <text x="160" y="199" fill="#818cf8" fontSize="8" fontFamily="JetBrains Mono, monospace" textAnchor="middle">MIC</text>
            </g>
            <g onClick={() => setSelected('volplus')}>
              <circle cx="189" cy="196" r="10" {...btnStyle('volplus')} />
              <text x="189" y="199" fill="#e6edf3" fontSize="8" fontFamily="JetBrains Mono, monospace" textAnchor="middle">V+</text>
            </g>

            {/* Media row */}
            <g onClick={() => setSelected('media')}>
              <circle cx="131" cy="222" r="9.5" {...btnStyle('media')} />
              <text x="131" y="225" fill="#e6edf3" fontSize="7.5" textAnchor="middle">⏮</text>
              <circle cx="160" cy="222" r="9.5" {...btnStyle('media')} />
              <text x="160" y="225" fill="#e6edf3" fontSize="7.5" textAnchor="middle">⏯</text>
              <circle cx="189" cy="222" r="9.5" {...btnStyle('media')} />
              <text x="189" y="225" fill="#e6edf3" fontSize="7.5" textAnchor="middle">⏭</text>
            </g>

            {/* 1-9 Numpad */}
            {[1, 2, 3, 4, 5, 6, 7, 8, 9].map((num, idx) => {
              const col = idx % 3;
              const row = Math.floor(idx / 3);
              const x = 121 + col * 29;
              const y = 240 + row * 22;
              return (
                <g key={num} onClick={() => setSelected('numpad')}>
                  <rect x={x} y={y} width="22" height="16" rx="4" {...btnStyle('numpad')} />
                  <text x={x + 11} y={y + 11.5} fill="#e6edf3" fontSize="9.5" fontFamily="JetBrains Mono, monospace" textAnchor="middle">{num}</text>
                </g>
              );
            })}

            {/* DEL, 0, Menu */}
            <g onClick={() => setSelected('del')}>
              <rect x="121" y="306" width="22" height="16" rx="4" {...btnStyle('del')} />
              <text x="132" y="317" fill="#fbbf24" fontSize="7.5" fontFamily="JetBrains Mono, monospace" textAnchor="middle">DEL</text>
            </g>
            <g onClick={() => setSelected('numpad')}>
              <rect x="150" y="306" width="22" height="16" rx="4" {...btnStyle('numpad')} />
              <text x="161" y="317.5" fill="#e6edf3" fontSize="9.5" fontFamily="JetBrains Mono, monospace" textAnchor="middle">0</text>
            </g>
            <g onClick={() => setSelected('menu')}>
              <rect x="179" y="306" width="22" height="16" rx="4" {...btnStyle('menu')} />
              <text x="190" y="317" fill="#5eead4" fontSize="7.5" fontFamily="JetBrains Mono, monospace" textAnchor="middle">☼</text>
            </g>

            <text x="160" y="340" fill="#6b7a8d" fontSize="9" fontWeight="700" fontFamily="JetBrains Mono, monospace" textAnchor="middle">G20S PRO</text>

            {/* Left side quick labels */}
            <text x="16" y="47" fill="#9aa9bb" fontSize="9">Power (IR)</text>
            <line x1="72" y1="44" x2="119" y2="44" stroke="#334155" strokeDasharray="2 2" />
            <text x="16" y="73" fill="#9aa9bb" fontSize="9">Pg+ / 飞鼠</text>
            <line x1="76" y1="70" x2="119" y2="70" stroke="#334155" strokeDasharray="2 2" />
            <text x="16" y="123" fill="#9aa9bb" fontSize="9">方向环 / OK</text>
            <line x1="78" y1="120" x2="124" y2="120" stroke="#334155" strokeDasharray="2 2" />
            <text x="16" y="199" fill="#9aa9bb" fontSize="9">音量 / 语音</text>
            <line x1="78" y1="196" x2="119" y2="196" stroke="#334155" strokeDasharray="2 2" />
            <text x="16" y="317" fill="#9aa9bb" fontSize="9">DEL / 背光</text>
            <line x1="76" y1="314" x2="119" y2="314" stroke="#334155" strokeDasharray="2 2" />
          </svg>
        </div>

        {/* Interactive Details & Quick Buttons */}
        <div className="lg:col-span-6 flex flex-col gap-3">
          <div className="rounded-lg border border-[#5eead4]/40 bg-[#0d1117] p-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
              <span className="font-semibold text-[#f0f6fc] text-sm">{active.name}</span>
              {active.tag && (
                <span className="text-xs font-mono text-[#5eead4]">{active.tag}</span>
              )}
            </div>
            <p className="text-xs text-[#9aa9bb] leading-relaxed m-0">{active.detail}</p>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5">
            {Object.values(REMOTE_BUTTONS).map((btn) => (
              <button
                key={btn.id}
                type="button"
                onClick={() => setSelected(btn.id)}
                className={`px-2.5 py-1.5 rounded-md text-left text-xs border transition-colors truncate ${
                  selected === btn.id
                    ? 'bg-[#5eead4]/15 border-[#5eead4]/60 text-[#5eead4] font-semibold'
                    : 'bg-[#171e28] border-[#263141] text-[#9aa9bb] hover:text-[#e6edf3]'
                }`}
              >
                {btn.name.split(' ')[0]} {btn.name.split(' ')[1] ?? ''}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function G20SIRLearningDiagram() {
  return (
    <div className="rounded-xl border border-[#263141] bg-[#121821] p-4 sm:p-5">
      <div className="text-xs font-mono tracking-wider text-[#5eead4] pb-3 mb-4 border-b border-[#263141]">
        IR 红外头对头学习示意图（支持 Power 与 Mute 两键）
      </div>
      <svg viewBox="0 0 640 165" className="w-full h-auto" role="img" aria-label="G20S PRO BT 红外学习距离1到3厘米示意图">
        <rect x="0" y="0" width="640" height="165" rx="8" fill="#0d1117" />
        {/* Table line */}
        <line x1="30" y1="126" x2="610" y2="126" stroke="#334155" strokeWidth="1.5" />

        {/* G20S Remote */}
        <rect x="70" y="64" width="180" height="50" rx="10" fill="#171e28" stroke="#5eead4" strokeWidth="1.6" />
        <text x="150" y="87" fill="#5eead4" fontSize="11" fontWeight="600" textAnchor="middle">G20S PRO BT</text>
        <text x="150" y="103" fill="#9aa9bb" fontSize="9" textAnchor="middle">① 长按 Power 3 秒至常亮</text>
        {/* IR emitter tip */}
        <circle cx="250" cy="89" r="5" fill="#5eead4" />

        {/* Gap 1-3cm */}
        <line x1="256" y1="89" x2="364" y2="89" stroke="#fbbf24" strokeWidth="2" strokeDasharray="4 3" />
        <rect x="275" y="42" width="70" height="22" rx="4" fill="#171e28" stroke="#fbbf24" strokeOpacity="0.6" />
        <text x="310" y="57" fill="#fbbf24" fontSize="10.5" fontWeight="700" fontFamily="JetBrains Mono, monospace" textAnchor="middle">1 – 3 cm</text>
        <text x="310" y="110" fill="#9aa9bb" fontSize="8.5" textAnchor="middle">发射头平放正对</text>

        {/* Original Remote */}
        <circle cx="370" cy="89" r="5" fill="#818cf8" />
        <rect x="370" y="64" width="190" height="50" rx="10" fill="#171e28" stroke="#818cf8" strokeWidth="1.6" />
        <text x="465" y="87" fill="#818cf8" fontSize="11" fontWeight="600" textAnchor="middle">原电视 / 盒子遥控器</text>
        <text x="465" y="103" fill="#9aa9bb" fontSize="9" textAnchor="middle">② 按下要学习的原按键</text>

        <text x="320" y="149" fill="#e6edf3" fontSize="10" textAnchor="middle">
          G20S 指示灯闪烁 3 下后长亮即学习成功 · 按任意其他键退出学习模式
        </text>
      </svg>
    </div>
  );
}
