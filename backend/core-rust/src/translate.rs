// translate 审批原文转直观卡 (第三刀: 自 main.rs 原文拆出, 行为不变)
use crate::json::J;
use crate::json_write::{obj, s};

// ---------- translate: 审批原文 -> 直观卡(制度: 无选项不许上屏) ----------
pub(crate) struct Plain {
    pub(crate) title: String,
    pub(crate) what: String,
    pub(crate) why: String,
    pub(crate) options: Vec<(String, String, String)>, // (label, effect, action)
}
pub(crate) fn plain_card(agent: &str, kind: &str, tool: &str, text: &str) -> Plain {
    let who = if agent.is_empty() { "一个执行者" } else { agent };
    let hay = format!("{} {} {}", tool, text, kind).to_ascii_lowercase();
    let has = |pats: &[&str]| pats.iter().any(|p| hay.contains(p));
    if has(&["web search", "websearch", "search the web", "联网搜索", "上网查"]) {
        return Plain {
            title: format!("{who}想上网查资料"),
            what: "他要联网搜索最新信息, 才能接着干手里的活。".into(),
            why: "联网是对外动作, 按制度要你或负责人点头; 不批他就只能凭已有知识干。".into(),
            options: vec![
                ("准他上网查".into(), "他立刻能搜, 活继续往下走".into(), "allow".into()),
                ("不准, 凭现有知识干".into(), "不联网, 结果可能不是最新".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总按制度处置".into(), "delegate".into()),
            ],
        };
    }
    if has(&["shell", "bash", "command", "terminal", "跑命令", "执行命令"]) {
        return Plain {
            title: format!("{who}想在电脑上跑一条命令"),
            what: "他要执行一条系统命令来推进手里的活(原文在下面折叠区)。".into(),
            why: "跑命令可能改动文件或环境, 按制度要你或负责人点头。".into(),
            options: vec![
                ("准他跑".into(), "命令立刻执行, 活继续".into(), "allow".into()),
                ("不准跑".into(), "他换别的办法, 可能慢一点".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总核对后再处置".into(), "delegate".into()),
            ],
        };
    }
    if has(&["edit", "write", "改文件", "写文件", "修改"]) {
        return Plain {
            title: format!("{who}想改一个文件"),
            what: "他要修改工作区里的文件(改哪、改什么在下面折叠区)。".into(),
            why: "改文件是落盘动作, 按制度要你或负责人点头。".into(),
            options: vec![
                ("准他改".into(), "文件立刻改, 活继续".into(), "allow".into()),
                ("不准改".into(), "文件不动, 他另想办法".into(), "deny".into()),
                ("交给小总定".into(), "你不用管, 小总核对后再处置".into(), "delegate".into()),
            ],
        };
    }
    if kind == "question" || has(&["question", "提问", "请问"]) {
        return Plain {
            title: format!("{who}有件事拿不准, 问你一句"),
            what: "问题和他的备选在下面, 点一个就行, 不用打字。".into(),
            why: "这一步他不敢替你做主, 定了才能往下走。".into(),
            options: vec![
                ("按他的备选来".into(), "用他给的第一个方案继续".into(), "answer".into()),
                ("交给小总定".into(), "你不用管, 小总替你答".into(), "delegate".into()),
                ("先放着".into(), "这件事暂停, 其他活不受影响".into(), "hold".into()),
            ],
        };
    }
    if kind == "plan" || has(&["plan", "计划"]) {
        return Plain {
            title: format!("{who}交了个计划, 等你点头"),
            what: "计划全文在下面折叠区, 卡面只说结论。".into(),
            why: "大活先定方向再动手, 免得做完才发现不是你要的。".into(),
            options: vec![
                ("就按这个计划干".into(), "他立刻开工".into(), "approve_plan".into()),
                ("退回再想想".into(), "他改计划, 不开工".into(), "keep_planning".into()),
                ("交给小总定".into(), "你不用管, 小总审完处置".into(), "delegate".into()),
            ],
        };
    }
    Plain {
        title: format!("{who}有件事等你拿主意"),
        what: "事情原文在下面折叠区; 卡面先说清: 这是他干活中途必须有人点头的一步。".into(),
        why: "没人点头他就停在这一步; 你点一个选项, 或交给小总, 都能往下走。".into(),
        options: vec![
            ("准了, 继续干".into(), "他立刻接着干".into(), "allow".into()),
            ("不准".into(), "他停下这一步, 换办法或等指示".into(), "deny".into()),
            ("交给小总定".into(), "你不用管, 小总按制度处置".into(), "delegate".into()),
        ],
    }
}
pub(crate) fn translate(input: &J) -> J {
    let cards: Vec<J> = match input {
        J::Arr(a) => a.clone(),
        J::Obj(_) => match input.get("cards") {
            Some(J::Arr(a)) => a.clone(),
            _ => vec![input.clone()],
        },
        _ => vec![],
    };
    let out: Vec<J> = cards
        .iter()
        .map(|c| {
            let agent = c.get("agent").map(|v| v.as_str()).unwrap_or("");
            let kind = c.get("kind").map(|v| v.as_str()).unwrap_or("");
            let tool = c.get("toolName").map(|v| v.as_str()).unwrap_or("");
            let text = [
                c.get("summary").map(|v| v.as_str()).unwrap_or(""),
                c.get("title").map(|v| v.as_str()).unwrap_or(""),
                c.get("text").map(|v| v.as_str()).unwrap_or(""),
            ]
            .join(" ");
            let p = plain_card(agent, kind, tool, &text);
            // 执行者自带备选时并入选项(转译后仍是可点的)
            let mut opts: Vec<J> = Vec::new();
            if let Some(J::Arr(qs)) = c.get("questions") {
                for q in qs {
                    if let Some(J::Arr(os)) = q.get("options") {
                        for o in os {
                            let label = o.as_str();
                            if !label.is_empty() {
                                opts.push(obj(vec![
                                    ("label", s(label)),
                                    ("effect", s("选这个, 他就按这个走")),
                                    ("action", s("answer")),
                                ]));
                            }
                        }
                    }
                }
            }
            for (label, effect, action) in &p.options {
                opts.push(obj(vec![
                    ("label", s(label)),
                    ("effect", s(effect)),
                    ("action", s(action)),
                ]));
            }
            assert!(!opts.is_empty(), "无选项的卡不许产出");
            obj(vec![
                ("id", c.get("id").cloned().unwrap_or(J::Null)),
                ("title", s(&p.title)),
                ("what", s(&p.what)),
                ("why", s(&p.why)),
                ("options", J::Arr(opts)),
                ("detail", s(text.trim())),
            ])
        })
        .collect();
    obj(vec![("cards", J::Arr(out))])
}
