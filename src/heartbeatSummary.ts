// 心跳投影读取方纯逻辑（加速学习28）：读 snapshot-loop-public.json
// （snapshot-loop-public/v1，scripts/heartbeat_projection.py 白名单
// 脱敏投影 + publish_web 同源双发）。本文件只做形状校验与文案
// 派生（无 JSX、无 fetch），横幅组件在 heartbeatBanner.tsx。
// 三态分开：读不到（组件层）/ 形状不对·过期（明标未知，不显
// 假 0、不把旧数当现状）/ 读到了显 state、年龄、stale、连续
// 失败、degradedCounts 与 reasons。字段缺失或 null 是「未知」
// 明标，不按 0/正常冒充；类型写错是形状坏，整卡 unknown。
// 本地接读≠空间已部署≠用户已看到，部署+入口真验前不报可见。

// 投影随 snapshot_loop 每轮（intervalSec 约 30 秒）生产，>300 秒
// 没新投影转过期明标；明显未来时间同样不可信。与 advisory /
// supervisor 同口径。
export const HEARTBEAT_MAX_AGE_MS = 300 * 1000;

export type HeartbeatView = {
  tone: "alert" | "ok" | "unknown";
  title: string;
  detail: string;
  lines: string[];
};

const isCount = (v: unknown): v is number =>
  typeof v === "number" && Number.isSafeInteger(v) && v >= 0;

// 年龄文案纯函数（可测）：负数是生成时间在未来（时钟超前）。
export function heartbeatAgeLabel(ageMs: number): string {
  if (!Number.isFinite(ageMs)) return "年龄未知";
  const sec = Math.round(Math.abs(ageMs) / 1000);
  const span = sec < 60 ? `${sec} 秒`
    : sec < 3600 ? `${Math.round(sec / 60)} 分钟`
    : `${Math.round(sec / 360) / 10} 小时`;
  return ageMs < 0 ? `约 ${span}后（时钟超前）` : `约 ${span}前`;
}

const clip = (s: string, max: number): string =>
  s.length > max ? `${s.slice(0, max)}…` : s;

// 加速学习29（刑部封驳返工）：byType 键对齐生产者
// heartbeat_projection.py 受理条件——_DEGRADED_KEY_RE
// （site[:行号]:ExcType[:logfail]，1~3 个冒号段）且每段非
// _token_like_key（≥16 位纯 ASCII 字母数字混合段不回显）且
// sanitize 打码的裸 key 段（sk-/gh[pousr]_/github_pat_ 起头
// 段变 [key]，原文不会出现）。生产者只回显合规键、不合规
// 只计 total，故前端见不合规键必是绕过生产者改写，整卡
// unknown 不回显（与既有路径键口径一致）。
const DEGRADED_KEY_RE =
  /^[A-Za-z][A-Za-z0-9_.\-]{0,31}(?::(?:[A-Za-z][A-Za-z0-9_.\-]{0,31}|\d{1,6})){1,3}$/;
const isTokenLikeSeg = (seg: string): boolean =>
  seg.length >= 16 && /^[A-Za-z0-9]+$/.test(seg)
  && /[A-Za-z]/.test(seg) && /\d/.test(seg);
const isBadDegradedKey = (k: string): boolean =>
  !DEGRADED_KEY_RE.test(k)
  || k.split(":").some((seg) => isTokenLikeSeg(seg)
    || /^(?:sk-|gh[pousr]_|github_pat_)/i.test(seg));

// 条件3 quota 单家读失败名单：与生产者 _valid_provider 同口径
// （严名形、token 形与裸 key 前缀拒收）。缺失/null 是未知明标
// 不按无失败算；[] 是已知无失败；形状坏整卡 unknown 不回显。
const PROVIDER_RE = /^[A-Za-z][A-Za-z0-9_-]{0,31}$/;
const isBadProvider = (name: unknown): boolean =>
  typeof name !== "string" || !PROVIDER_RE.test(name)
  || isTokenLikeSeg(name)
  || /^(?:sk-|gh[pousr]_|github_pat_)/i.test(name);

// reasons 第二层防线：生产者已脱敏，前端再见疑似未脱敏串
// （绝对/Windows/UNC/~/相对上跳路径、凭据头、token 前缀、
// URL 内嵌凭据、≥32 位 hex、控制符）只遮蔽该条不回显，
// 其余真字段照显；清单与前置条件对齐生产者 sanitize 全集
// （_ABS_PATH_RE/_HOME_RE 负向断言、_SECRET_KV_RE、
// _AUTH_HEADER_RE、_BASIC_BARE_RE、_HEX_RE、_URL_CRED_RE
// ——scheme 形任意 userinfo 都遮蔽不要求 user:pass 冒号，
// token 作 userinfo 同拦；加速学习30 协议相对 //user@host
// 仅用户名形同遮蔽（@ 在首个 / 前即 userinfo），//host/path、
// //host/@user、//host?x=@y 照显；返工对齐生产者 /{2,}：
// ///user@host、////user@host 及编码形同遮蔽，///host/path、
// ///host/@user 照显；UNC 双反斜杠+非空对齐生产者
// _UNC_PATH_RE（无尾反斜杠形 \\user@host 及编码形同遮蔽）；
// 返工2 非标准分隔符与生产者同口径：scheme 后斜杠 0~2 个
// 同遮（https:/user:pass@host、https:user@host 及编码形，
// 代价 note:alice@host 类无空格冒号+@ 形被遮属安全侧，
// https:host/path 无 @、时间/比例冒号照显），相对敏感段
// 段间分隔符一个以上同遮（secret//key、secret\/key 及
// 编码形，docs//keyboard.md 照显；起头 //secret/key、
// //home/user/key 协议相对 host 段形保持照显）；返工2
// 全量自查同类另修：引号内 "//home/user/key" 生产者
// _QUOTED_PATH_RE 遮（内含 /home/）、前端原照显，补引号内
// 双斜杠根分支对齐（无引号 //home 仍照显、引号内
// "//host/path"/"//secret/key" 照显）；返工3 正反混合斜杠
// 与生产者同口径：scheme 分隔 :[/\\]{0,2}、协议相对
// [/\\]{2,}（https:/\\/user@host、https:\\/user@host、
// /\\/user@host、\\/\\/user@host 及编码形遮蔽），userinfo
// 字符类排除反斜杠（@ 在反斜杠后是路径段形照显），协议
// 相对前置反斜杠不算起头（a\\/\\user@host 与 a//user@host
// 同口径照显，a\\\\/user@host 是 UNC 既有口径遮），
// https:\\host/path 无 @、\\/host/path、a\\/user@host 照显；
// 引号内根路径混合分隔 [/\\]+(home|…)[/\\] 对齐生产者
// _QUOTED_PATH_RE（"//home\\user\\file.txt"、
// "/\\home/user/file.txt" 及单分隔 "/home\\user/file.txt"、
// 引号内嵌 "a/home/user/file.txt" 生产者整段剥同遮，明标
// 同类另修；"//host/path"、"//home" 根后无分隔照显）；
// 相对路径含 secret/key/
// token/credential 独立段、AKIA/ASIA 形、URL 编码一至二层
// 解码后命中者同遮蔽，均与生产者同口径）；加速学习31
// observe 六形与 tilde 对齐同批同口径：无引号根路径起头
// 分隔扩正反/混合形（\home\user、/home\user、\/home\user、
// /\home\user、\tmp\file、/tmp\file、\var\log\file 及编码形
// 遮蔽，根名表锚定；//home/user/key 协议相对 host 段形、
// a/home/user、a\home\user、a\b、\tmp 裸形、\home 裸形照显，
// /home 裸形遮属前端既有宽口径不变）；混合 UNC 只认三段形
// \/seg\seg[/\]seg（\/server\share\file、/\server\share\file
// 遮蔽，两段 \/host\path、/\host\path、\/host/path 照显明标
// 残余口径）；tilde 分隔扩正反（~\user\file、~user\file、
// "~\user\file" 遮蔽）且补裸 ~user 遮蔽对齐生产者
// _TILDE_PATH_RE（代价 ~beta 类字母起头 ~词被遮属安全侧，
// ~30 秒、1~2 照显）；同类另修前端既有 ../ 分支分隔扩
// ..[/\]（..\outside\file 遮蔽，生产者普通相对路径照显属
// 前端宽口径，明标）；加速学习32 与生产者同批同口径补
// 31 残余/explore：点/连字符前置 home/Users 形遮蔽
// （.\home\user\file、./home/user/file、-/home/user/file、
// --/home/user/file，根名锚定+须用户段，./data/x.json、
// ./homework/file、-/homework/file 照显）；双正斜杠+根名+
// 反斜杠形遮蔽（//home\user\file、//tmp\file、
// ///home\user，反斜杠尾段非协议相对 URL 形，
// //home/user/key、//host/path 正斜杠形照显）；混合 UNC
// 三段形分隔序扩 \/seg/seg\seg（\/server/share\file、
// /\server/share\file、含空格共享名遮蔽，\/seg/seg/seg
// 全正斜杠与两段形照显残余口径不变）。生产者同批补齐
// 前端既有宽口径：根名大小写不敏感（i 旗）、~30/path、
// ../与..\上跳、裸 /home 与 \home\ 尾分隔形，
// 另补中文
// 写法：路径紧贴冒号/等号/全角括号、键值全角冒号、Windows
// 正斜杠。不做熵检测，避免误伤正常中文原因
// （authorization failed、cookie 校验失败照显）。
// 相对路径含敏感独立段（与生产者 _SEG/_SENS_SEG/
// _REL_SECRET_PATH_RE 同构）：keyboard/secretary/tokenizer
// 不误伤，password 仅文件名形，.env.example/id_rsa.pub
// 照显，普通相对文件名照显。
// REL_SEG/SENS_SEG/REL_SECRET_PATH_PATTERN 定义在 fw 助手之后
// （加速学习35 全角/转义段名须 fw）。
// 加速学习34（33残余explore四类双端同口径）：全角键名/scheme、
// \u0022键引号、裸Digest、camelCase复合键。fw 逐字全角字母类
// （半/全角混写同认，不做NFKC免改正常全角文逐字照显）；fwcap
// 首字母大写类供camel后缀。引号容错扩 \u0022/\u0027转义引号+
// 弯引号/反引号；分隔符扩 \u003a/\u003d/\uff1a/\uff1d；空格扩
// \u0020。均锚定凭据键/scheme附近，不做全量解码。
// 加速学习35（34残余三类双端同口径，与生产者同构）：①字母转义
// 键名/scheme（tok\u0065n=/bear\u0065r 类）fw 逐字母加 \uXXXX
// 转义备选（ASCII/全角大小写四形），锚定凭据词表不做全量解码，
// 正常转义讨论串照显；②scheme/键无分隔引号粘连 ASCII 门；
// ③全角斜杠/根名路径（／home／user），中文／英文等照显。
// 加速学习36（35残余四类双端同口径，与生产者同构）：其他分隔符
// 粘连（|/@/^/&/#/%/+/*/!/?/;/,/$/~ 全角/转义形）、其余 Unicode
// 括号对、空括号/空引号对后粘连、新头名/键名（www-authenticate/
// jwt/signature/hmac/passphrase/database-url/connection-string），
// 各值门不变（token|count=3/bearer@校验失败/jwt 校验失败照显）。
// 36返工（刑部conditional 64形，与生产者同构）：分隔/空对双侧
// 空格、嵌套空对、空对内夹杂、注释括号/引号后粘连、新键
// camel/复数/段组合（复数与头 camel 走值门键
// signatures=enabled/wwwAuthenticate=Bearer 照显）、其余分隔符/
// 零宽/Unicode 括号同批扩表。36返工3（刑部终复审conditional
// 105形，与生产者同构）：值门键生成式（词干/前缀×头段×尾
// s/es/Values/Headers/snake尾段复数、服务名×url/uri组合）、
// 分隔表按 Unicode 段生成（FE00-FE0F/FFF0-FFFF/标签/Cf/数学/
// 符号/标点段，句读后不吃空格不变）、括号扩29D8/29DA/2E55-
// 2E5C及同族FE17/FE18、FE47/FE48，各值门不变。
const uesc = (code: number): string => String.raw`\\u`
  + code.toString(16).padStart(4, "0").split("").map((c) =>
    /\d/.test(c) ? c : `[${c}${c.toUpperCase()}]`).join("");
// \uXXXX 码点集紧凑 trie（36返工，与生产者 _uesc_set 同义）。
const uescSet = (codes: number[]): string => {
  type Trie = { [k: string]: Trie };
  const root: Trie = {};
  for (const c of codes) {
    let node = root;
    for (const ch of c.toString(16).padStart(4, "0"))
      node = node[ch] ??= {};
    node[""] = {};
  }
  const emit = (node: Trie): string => {
    const alts = Object.keys(node).filter(Boolean).sort().map((ch) =>
      (/\d/.test(ch) ? ch : `[${ch}${ch.toUpperCase()}]`)
      + emit(node[ch]));
    if (!alts.length) return "";
    const body = alts.length === 1 ? alts[0]
      : `(?:${alts.join("|")})`;
    return body + ("" in node ? "?" : "");
  };
  return String.raw`\\u` + emit(root);
};
const fw = (word: string): string => [...word].map((ch) => {
  if (ch === "_" || ch === "-")
    return String.raw`(?:[_\-\uff3f\uff0d]|` + uesc(ch.charCodeAt(0))
      + `|` + uesc(ch.charCodeAt(0) + 0xfee0) + `)`;
  if (/\d/.test(ch))
    return `(?:[${ch}${String.fromCharCode(ch.charCodeAt(0) + 0xfee0)}]`
      + `|${uesc(ch.charCodeAt(0))}|${uesc(ch.charCodeAt(0) + 0xfee0)})`;
  const lo = ch.toLowerCase(), up = ch.toUpperCase();
  return `(?:[${lo}${up}`
    + `${String.fromCharCode(lo.charCodeAt(0) + 0xfee0)}`
    + `${String.fromCharCode(up.charCodeAt(0) + 0xfee0)}]`
    + `|${uesc(lo.charCodeAt(0))}|${uesc(up.charCodeAt(0))}`
    + `|${uesc(lo.charCodeAt(0) + 0xfee0)}`
    + `|${uesc(up.charCodeAt(0) + 0xfee0)})`;
}).join("");
const fwcap = (word: string): string => {
  const up = word[0].toUpperCase();
  return `(?:[${up}`
    + `${String.fromCharCode(up.charCodeAt(0) + 0xfee0)}]`
    + `|${uesc(up.charCodeAt(0))}|${uesc(up.charCodeAt(0) + 0xfee0)})`
    + fw(word.slice(1));
};
// 精确大小写词或逐字母 \u 转义形（JWT eyJ/sk- 类）。
const esc = (word: string): string => [...word].map((ch) =>
  `(?:${ch}|${uesc(ch.charCodeAt(0))})`).join("");
const LETTER_ESC = String.raw`\\u(?:00(?:4[1-9a-fA-F]|5[0-9aA]|6[1-9a-fA-F]|7[0-9aA])|[fF][fF](?:2[1-9a-fA-F]|3[0-9aA]|4[1-9a-fA-F]|5[0-9aA]))`;
const LOWER_ESC = String.raw`\\u(?:00(?:6[1-9a-fA-F]|7[0-9aA])|[fF][fF](?:4[1-9a-fA-F]|5[0-9aA]))`;
const UPPER_ESC = String.raw`\\u(?:00(?:4[1-9a-fA-F]|5[0-9aA])|[fF][fF](?:2[1-9a-fA-F]|3[0-9aA]))`;
// 全角斜杠/反斜杠类：正/反/混合分开，协议相对与混合区分平移。
const SLF = String.raw`(?:[/／]|\\u(?:002[fF]|ff0[fF]))`;
const SLB = String.raw`(?:[\\＼]|\\u(?:005[cC]|ff3[cC]))`;
const SL = String.raw`(?:[/\\／＼]|\\u(?:002[fF]|005[cC]|ff0[fF]|ff3[cC]))`;
const MIXSL = `(?:${SLB}${SLF}|${SLF}${SLB})`;
const ROOT_HOME = ["home", "Users"].map(fw).join("|");
const ROOT_OTHER = ["root", "tmp", "var", "etc", "opt", "usr",
  "private", "mnt", "data", "srv", "proc", "sys", "workspace",
  "run", "bin", "sbin", "lib", "lib64", "Volumes", "snap", "boot",
  "dev", "media"].map(fw).join("|");
const ROOT_ALL = `${ROOT_HOME}|${ROOT_OTHER}`;
// 相对敏感段（加速学习35③全角平移，与生产者同构）：
// secret／key、ｓｅｃｒｅｔ／ｋｅｙ 遮；docs／keyboard.md、
// config／.env.example、／／secret／key 照显。
const REL_SEG = String.raw`(?:[A-Za-z0-9_.\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19\uff3f\uff0e\uff0d]|`
  + LETTER_ESC + `)+`;
const SEGSEP = String.raw`(?:[_.\-＿．－]|\\u(?:005[fF]|002[deDE]|ff3[fF]|ff0[deDE]))`;
const ALNUM_RUN = String.raw`(?:[A-Za-z0-9\uff21-\uff3a\uff41-\uff5a\uff10-\uff19]|`
  + LETTER_ESC + `)+`;
const SENS_WORD = ["secret", "key", "token", "credential"]
  .map((w) => `${fw(w)}(?:${fw("s")})?`).join("|");
const SENS_SEG =
  `(?:(?:${ALNUM_RUN}${SEGSEP})*(?:${SENS_WORD}|`
  + ["apikey", "secretkey", "privatekey", "accesstoken"].map(fw).join("|")
  + String.raw`|[.．]` + fw("env") + `|${fw("id_rsa")}|${fw("id_ed25519")})`
  + String.raw`[0-9\uff10-\uff19]*(?![.．](?:`
  + ["example", "sample", "template", "pub"].map(fw).join("|")
  + `)(?=$|${SL}|` + String.raw`[\s"',}\]:;)，。；：）】”’]))`
  + `(?:${SEGSEP}${ALNUM_RUN})*`
  + String.raw`(?![A-Za-z0-9_\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19\uff3f\uff0d])`
  + `|(?:${ALNUM_RUN}[.．])+${fw("env")}`
  + String.raw`(?![.．](?:`
  + ["example", "sample", "template"].map(fw).join("|")
  + `)(?=$|${SL}|` + String.raw`[\s"',}\]:;)，。；：）】”’]))`
  + `(?:[.．]${ALNUM_RUN})*`
  + String.raw`(?![A-Za-z0-9_\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19\uff3f\uff0d])`
  + `|(?:${ALNUM_RUN}${SEGSEP})*(?:${fw("password")}|${fw("passwd")})`
  + `(?:[.．]${ALNUM_RUN})?`
  + String.raw`(?=$|[\s"',}\]:;)，。；：）】”’]))`;
const REL_SECRET_PATH_PATTERN =
  String.raw`(?<![A-Za-z0-9_/.\-／．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])` + SLF + `?(?:`
  + String.raw`(?:[.．]{1,2}` + SL + `+)(?:${REL_SEG}${SL}+)*${SENS_SEG}(?:${SL}+${REL_SEG})*`
  + `|(?:${REL_SEG}${SL}+)+${SENS_SEG}(?:${SL}+${REL_SEG})*`
  + `|${SENS_SEG}(?:${SL}+${REL_SEG})+)`;
// 37返工①: 转义引号 JSON 形同认且多重反斜杠同认（生产者同口径）。
const Q = String.raw`(?:\\u002[27]|\\*["'` + "`" + String.raw`“”‘’„‚])?`;
const SP = String.raw`(?:\s|\\u0020)`;
const SEP = String.raw`(?:[:：=＝]|\\u(?:003[adAD]|ff1[adAD]))`;
const BND = String.raw`(?:(?<![A-Za-z0-9_])|(?<=\\u0022)|(?<=\\u0027)|(?<=\\u[0-9a-fA-F]{4}))`;
// 加速学习35②: 无分隔引号/括号粘连（bearer"值"/bearer\u0022值），
// 段内 ASCII 门，bearer"校验失败" 照显（生产者同口径）。
const QOPEN = String.raw`(?:\\u002[27]|\\?["'` + "`" + String.raw`“‘„‚])`;
const QSEG_GATED = `${SP}*`
  + String.raw`(?:\\u002[27](?=(?:(?!\\u002[27])[^\r\n])*[A-Za-z0-9])(?:(?!\\u002[27])[^\r\n])*(?:\\u002[27])?|\\+["'](?=(?:\\(?!["'])|[^"'\\])*[A-Za-z0-9])(?:\\(?!["'])|[^"'\\])*(?:\\+["'])?|["'`
  + "`" + String.raw`“‘„‚](?=(?:\\.|[^"'` + "`"
  + String.raw`“”‘’„‚\\])*[A-Za-z0-9])(?:\\.|[^"'` + "`"
  + String.raw`“”‘’„‚\\])*["'` + "`" + String.raw`”’“‘]?)`;
// 加速学习35返工（刑部conditional）：尖/花括号 <>＜＞{}｛｝
// 并入既有括号粘连类（含 \uXXXX 转义括号形，转义开段门不计
// 闭括号转义自身 ASCII），各值门不变（token<count>=3、
// bearer<校验失败> 照显）；斜杠粘连 bearer/值 同族扩
// scheme/键/头名（斜杠类 SL 含／＼与转义斜杠，
// bearer/校验失败 照显，键斜杠值门同括号 password/reset
// 照显；头名/digest 斜杠 ASCII 门同其括号/引号门），
// 与生产者同口径。
// 加速学习36②: 其余 Unicode 括号对并入括号粘连类（〔〕«»‹›
// 〖〗〘〙〚〛﹤﹥⟨⟩⟪⟫⟦⟧⟬⟭⟮⟯⦃⦄…⦗⦘⁅⁆﴾﴿｟｠﹝﹞﹙﹚﹛﹜｢｣⸨⸩
// ❨❩…❴❵⸢⸣⸤⸥〝〞﹁﹂﹃﹄︵︶…︿﹀［］，含 \uXXXX 转义形），
// 与生产者同表同构；各值门不变（bearer«校验失败»/token«count»
// 照显）。
const BRACKET_PAIRS: [number, number][] = [
  [0x5b, 0x5d], [0x28, 0x29], [0x7b, 0x7d], [0x3c, 0x3e],
  [0x3010, 0x3011], [0xff08, 0xff09], [0x300a, 0x300b],
  [0x300c, 0x300d], [0x300e, 0x300f], [0x3008, 0x3009],
  [0xff1c, 0xff1e], [0xff5b, 0xff5d], [0xff3b, 0xff3d],
  [0x3014, 0x3015], [0x00ab, 0x00bb], [0x2039, 0x203a],
  [0x3016, 0x3017], [0x3018, 0x3019], [0x301a, 0x301b],
  [0xfe64, 0xfe65], [0x27e8, 0x27e9], [0x27ea, 0x27eb],
  [0x27e6, 0x27e7], [0x27ec, 0x27ed], [0x27ee, 0x27ef],
  [0x2983, 0x2984], [0x2985, 0x2986], [0x2987, 0x2988],
  [0x2989, 0x298a], [0x298b, 0x298c], [0x298d, 0x298e],
  [0x298f, 0x2990], [0x2991, 0x2992], [0x2993, 0x2994],
  [0x2995, 0x2996], [0x2997, 0x2998], [0x2045, 0x2046],
  [0xfd3e, 0xfd3f], [0xff5f, 0xff60], [0xfe5d, 0xfe5e],
  [0xfe59, 0xfe5a], [0xfe5b, 0xfe5c], [0xff62, 0xff63],
  [0x2e28, 0x2e29], [0x2768, 0x2769], [0x276a, 0x276b],
  [0x276c, 0x276d], [0x276e, 0x276f], [0x2770, 0x2771],
  [0x2772, 0x2773], [0x2774, 0x2775], [0x2e22, 0x2e23],
  [0x2e24, 0x2e25], [0x301d, 0x301e], [0xfe41, 0xfe42],
  [0xfe43, 0xfe44], [0xfe35, 0xfe36], [0xfe37, 0xfe38],
  [0xfe39, 0xfe3a], [0xfe3b, 0xfe3c], [0xfe3d, 0xfe3e],
  [0xfe3f, 0xfe40],
  [0x207d, 0x207e], [0x208d, 0x208e], [0x27c5, 0x27c6],
  [0x23a1, 0x23a4], [0x2e1c, 0x2e1d], [0x27c3, 0x27c4],
  [0x27c8, 0x27c9], [0x27ca, 0x27cb], [0x29fc, 0x29fd],
  [0x29fe, 0x29ff], [0x2e02, 0x2e03], [0x2e04, 0x2e05],
  [0x2e09, 0x2e0a], [0x2e0c, 0x2e0d], [0x2e20, 0x2e21],
  [0x2e26, 0x2e27], [0x239b, 0x239e], [0x239d, 0x23a0],
  [0x23a3, 0x23a6], [0x23a7, 0x23ab], [0x23a9, 0x23ad],
  [0x23b0, 0x23b1], [0x2308, 0x2309], [0x230a, 0x230b],
  [0x2329, 0x232a],
  // 36返工2G: 其余 Unicode 括号9对（⸙ 单符同开闭，生产者同表）
  [0xa9c1, 0xa9c2], [0x0f3a, 0x0f3b], [0x0f3c, 0x0f3d],
  [0x169b, 0x169c], [0x231c, 0x231d], [0x23de, 0x23df],
  [0x2e19, 0x2e19], [0x23b4, 0x23b5], [0x231e, 0x231f],
  // 36返工3G: 终复审4对+同族竖排括号（生产者同表）
  [0x29d8, 0x29d9], [0x29da, 0x29db], [0x2e55, 0x2e56],
  [0x2e57, 0x2e58], [0x2e59, 0x2e5a], [0x2e5b, 0x2e5c],
  [0xfe17, 0xfe18], [0xfe47, 0xfe48],
];
const clsInner = (chars: string): string =>
  chars.replace(/[\\\]\^\-]/g, "\\$&");
const BOPEN_CHARS = BRACKET_PAIRS.map(([o]) =>
  String.fromCharCode(o)).join("");
const BCLOSE_CHARS = BRACKET_PAIRS.map(([, c]) =>
  String.fromCharCode(c)).join("");
const BOPEN_LIT = `[${clsInner(BOPEN_CHARS)}]`;
const BCLOSE_LIT = `[${clsInner(BCLOSE_CHARS)}]`;
const BOPEN_ESC = uescSet(BRACKET_PAIRS.map(([o]) => o));
const BCLOSE_ESC = uescSet(BRACKET_PAIRS.map(([, c]) => c));
const BCLOSE_INNER = clsInner(BCLOSE_CHARS);
// 算法名段豁免（hmac-sha256/jwt-hs256/signature<rs256> 照显；
// 段后接 =/: 的 KV 形与粘连长串不豁免），与生产者同口径。
const ALGO = String.raw`(?:sha\d+|md5|hs\d+|rs\d+|es\d+|ps\d+|aes\d+|rsa\d+|blake2[bs]|argon2(?:id|i|d)?|bcrypt|scrypt|pbkdf2|ecdsa|eddsa|ed25519|x25519|chacha20|poly1305)`;
// 38返工2③: 尾界补反引号同直/弯引号（`localhost:8983` 状态
// 豁免原因尾界缺反引号失效过遮，生产者同构）。
const ALGO_BOUND = String.raw`(?=$|[\s"'` + "`" + String.raw`,}\];”’${BCLOSE_INNER}]|\\+["'` + "`" + String.raw`”’])`;
// 值门状态/方案词豁免（36返工，与生产者同口径）。
const STATUS = String.raw`(?:[bB]earer|[bB]asic|[dD]igest|[nN]egotiate|[nN]tlm|[eE]nabled|[dD]isabled|[rR]equired|[oO]ptional|[mM]issing|[eE]xpired|[iI]nvalid|[vV]alid|[tT]rue|[fF]alse|[nN]one|[nN]ull|[pP]resent|[aA]bsent|[pP]olicy|[cC]ount|[fF]ailed|[fF]ailure|[sS]uccess|[cC]onfigured|[uU]nconfigured|[uU]nknown|[eE]rror|[lL]ocalhost(?::\d{1,5})?)`;
const BSEG_GATED = `${SP}*`
  + BOPEN_LIT + String.raw`(?=[^${BCLOSE_INNER}\r\n]*[A-Za-z0-9])[^${BCLOSE_INNER}\r\n]*` + BCLOSE_LIT + "?"
  + `|${SP}*${BOPEN_ESC}(?=(?:(?!${BCLOSE_ESC})[^${BCLOSE_INNER}\r\n])*[A-Za-z0-9])(?:(?!${BCLOSE_ESC})[^${BCLOSE_INNER}\r\n])*(?:${BCLOSE_ESC}|${BCLOSE_LIT})?`;
// 键括号粘连值门：段内含数字或 >=8 位连续字母数字才遮
// （token[count]/token<count> 照显，生产者同口径）。
const BSEG_VALUE_GATED = `${SP}*`
  + BOPEN_LIT + String.raw`(?![ \t]*(?:${ALGO}|${STATUS})(?=$|[ \t\r\n"',}\];:：${BCLOSE_INNER}]))`
  + String.raw`(?=[^${BCLOSE_INNER}\r\n]*(?:\d|[A-Za-z0-9]{8}))[^${BCLOSE_INNER}\r\n]*` + BCLOSE_LIT + "?"
  + `|${SP}*${BOPEN_ESC}` + String.raw`(?![ \t]*(?:${ALGO}|${STATUS})(?=$|[ \t\r\n"',}\];:：\\${BCLOSE_INNER}]))`
  + String.raw`(?=(?:(?!${BCLOSE_ESC})[^${BCLOSE_INNER}\r\n])*(?:\d|[A-Za-z0-9]{8}))(?:(?!${BCLOSE_ESC})[^${BCLOSE_INNER}\r\n])*(?:${BCLOSE_ESC}|${BCLOSE_LIT})?`;
// 斜杠粘连段：门段止于 =/:（token/count=3 类不因尾数误遮）。
const SL_STICK = String.raw`(?:[/／]|\\(?!u[0-9a-fA-F]{4})|＼|\\u(?:002[fF]|005[cC]|ff0[fF]|ff3[cC]))`;
const SSEG_GATED = `${SP}*` + SL_STICK + String.raw`(?=[^\s"',}\]=:：]*[A-Za-z0-9])[^\s"',}\]]+`;
const SSEG_VALUE_GATED = `${SP}*` + SL_STICK
  + String.raw`(?!(?:${ALGO}|${STATUS})${ALGO_BOUND})`
  + String.raw`(?=[^\s"',}\]=:：]*(?:\d|[A-Za-z0-9]{8}))[^\s"',}\]]+`;
// 加速学习36①: 其他分隔符粘连 bearer|值/bearer@值/password|值
// 及 ^&#%+*!?;,/$/~ 同病（全角/\u转义/反斜杠转义形同认，闭括号
// 作分隔同认 bearer>值）；scheme/头名 ASCII 门、凭据键值门不变
// （token|count=3/bearer@校验失败/password|reset 照显）。句读分隔
// ,;!? 后不吃空格（bearer, failed/token, password 散文照显），
// 其余分隔后可夹空格。词连接符 .-_ 仅值门键与 base64/长串门
// scheme 同认（bearer-token/digest-auth 复合名照显；
// bearer/digest/头名 .-_ 后长含数字串另走 WSEG_LONG_GATED）。
// %20 编码空格不算分隔（authorization%20failed 照显，
// bearer%20值 解码命中走编码检测），与生产者同口径。
// 36返工3F: 分隔表按 Unicode 段生成（生产者同表同构）——变体
// 选择符/特殊区/标签/Cf格式符全段/组合记号/通用标点/数学/
// 箭头/符号/补充标点/CJK标点/小型竖排形式/象形符号段整段入
// 非句读类；句读码点只入句读类后不吃空格。锚定+值门不变
// （bearer·校验失败/token·count=3 照显）。星平面只入字面类。
// 加速学习37④: 未列分隔段同族整段入表（生产者同表）——Latin
// 扩展-D 修饰符号 Sk 段 A700-A716/A720-A721/A789-A78A（含
// U+A789 修饰冒号，BMP 转义形同认）、Kharoshthi 标点
// 10A50-10A58（U+10A50）、Duployan 尾段 1BC9C-1BC9F
// （U+1BC9D）；锚定+各值门不变（bearer꞉校验失败照显）。
const SEP_RANGES: [number, number][] = [
  [0x00a2, 0x00be], [0x00d7, 0x00d7], [0x00f7, 0x00f7],
  [0x02b0, 0x02ff], [0x0300, 0x036f],
  [0x0387, 0x0387], [0x0600, 0x0605], [0x061c, 0x061c],
  [0x06dd, 0x06dd], [0x070f, 0x070f], [0x0890, 0x0891],
  [0x08e2, 0x08e2], [0x115f, 0x1160], [0x16eb, 0x16ed],
  [0xa700, 0xa716], [0xa720, 0xa721], [0xa789, 0xa78a],
  [0x17b4, 0x17b5], [0x1800, 0x180f], [0x1ab0, 0x1aff],
  [0x1dc0, 0x1dff], [0x2000, 0x2025], [0x2027, 0x203b],
  [0x203e, 0x2046], [0x204a, 0x206f], [0x20d0, 0x20ff],
  [0x2100, 0x2129], [0x212b, 0x214f], [0x2150, 0x218f], [0x2190, 0x21ff],
  [0x2200, 0x22ff], [0x2300, 0x23ff], [0x2400, 0x245f],
  [0x2460, 0x24ff], [0x2500, 0x259f], [0x25a0, 0x25ff],
  [0x2600, 0x26ff], [0x2700, 0x27bf], [0x27c0, 0x27ef],
  [0x27f0, 0x27ff], [0x2800, 0x28ff], [0x2900, 0x297f],
  [0x2980, 0x29ff], [0x2b00, 0x2bff], [0x2e00, 0x2e17],
  [0x2e19, 0x2e2d], [0x2e2f, 0x2e7f], [0x2ff0, 0x2fff],
  [0x3000, 0x3001], [0x3003, 0x303f], [0x3164, 0x3164],
  [0x3099, 0x309f], [0x30a0, 0x30a0], [0x30fb, 0x30ff],
  [0x3200, 0x32ff], [0xfe00, 0xfe51], [0xfe53, 0xfe53],
  [0xfe55, 0xfe55], [0xfe58, 0xfe6f], [0xfeff, 0xfeff],
  [0xff3b, 0xff3b], [0xff3d, 0xff3e], [0xff40, 0xff40],
  [0xff5b, 0xff60], [0xff62, 0xff63], [0xff65, 0xff65],
  [0xffa0, 0xffa0], [0xfff0, 0xffff],
  [0x10a50, 0x10a58],
  [0x110bd, 0x110bd], [0x110cd, 0x110cd],
  [0x13430, 0x1343f], [0x16fe0, 0x16fff],
  [0x1bc9c, 0x1bc9f], [0x1bca0, 0x1bca3],
  [0x1d100, 0x1d1ff],
  [0x1f000, 0x1f02f], [0x1f0a0, 0x1f0ff],
  [0x1f100, 0x1f1ff], [0x1f300, 0x1f5ff],
  [0x1f600, 0x1f64f], [0x1f650, 0x1f8ff],
  [0x1f900, 0x1f9ff], [0x1fa00, 0x1faff],
  [0xe0000, 0xe007f], [0xe0100, 0xe01ef],
];
const SEP_RANGE_INNER = SEP_RANGES.map(([a, b]) => b <= 0xffff
  ? String.raw`\u` + a.toString(16).padStart(4, "0")
    + String.raw`-\u` + b.toString(16).padStart(4, "0")
  : String.raw`\u{` + a.toString(16) + String.raw`}-\u{`
    + b.toString(16) + "}").join("");
const SEP_BMP_CODES: number[] = [];
for (const [a, b] of SEP_RANGES)
  if (a <= 0xffff)
    for (let cp = a; cp <= Math.min(b, 0xffff); cp++)
      SEP_BMP_CODES.push(cp);
const DSEP_BASE = "|@^&#+*$~｜＠＾＆＃＋＊＄～";
const DSEP_SENT_PUNCT = "!?;,！？；，。…‽¡¿｡‼⁇⁈⁉⸮⸘﹒﹔﹖﹗．､";
const sepAlt = (chars: string, escChars: string,
    bsPunct: string, rangeInner = "",
    escCodes: number[] = []): string =>
  `(?:[${clsInner(chars)}${rangeInner}]|`
  // 星平面分隔符只入字面类，转义形不生成
  + uescSet([...escChars].filter((c) => (c.codePointAt(0) ?? 0) <= 0xffff)
      .map((c) => c.charCodeAt(0)).concat(escCodes))
  + `|\\\\[${clsInner(bsPunct)}])`;
const DSEP_NS = `(?:${sepAlt(DSEP_BASE + BCLOSE_CHARS,
    DSEP_BASE, "|@^&#+*$~", SEP_RANGE_INNER, SEP_BMP_CODES)}`
  + String.raw`|(?:[%％]|\\u0025|\\uff05|\\%)(?![2２][0０]))`;
const DSEP_SENT = sepAlt(DSEP_SENT_PUNCT, DSEP_SENT_PUNCT, "!?;,");
const DSEP_ANY = `(?:${DSEP_NS}|${DSEP_SENT})`;
const JOINER = sepAlt("-_.－＿．", "-_.－＿．", "-_.");
// 加速学习36③: 空括号/空引号对后直接粘值 bearer<>值/bearer{}值/
// bearer""值（错配/转义/夹空格空对、多空对连排同认）；门同括号
// 粘连（bearer<>校验失败/token<>count=3 照显）。
// 36返工B/D: 空对内夹杂/嵌套空对（生产者同构，字母数字不入内层）。
const EMPTY_INNER_BASE = String.raw`[ \t|@^&#%+*$~!?;,/\\\-_."'` + "`"
  + clsInner(DSEP_BASE + DSEP_SENT_PUNCT) + SEP_RANGE_INNER + "]";
const EMPTY_INNER = EMPTY_INNER_BASE.slice(0, -1) + ":=：＝]";
const EMPTY_PAIR = `(?:${BOPEN_LIT}|${BOPEN_ESC})`
  + `(?:${EMPTY_INNER}|\\\\u[0-9a-fA-F]{4}`
  + `|[${clsInner(BOPEN_CHARS + BCLOSE_CHARS)}]){0,16}`
  + `(?:${BCLOSE_LIT}|${BCLOSE_ESC})`;
// 空引号对内不认 :=（JSON 下一字段不误吃，生产者同构）。
const EMPTY_QUOTE = String.raw`(?:\\u002[27]|\\?["'` + "`"
  + String.raw`“‘„‚])` + EMPTY_INNER_BASE + "*"
  + String.raw`(?:\\u002[27]|\\?["'` + "`"
  + String.raw`”’“‘])`;
// 36返工2E: 注释段入段序列（分隔/空对+注释组合串联，生产者
// 同构）；状态词段豁免同值门（cookie<:>enabled 照显）。
const COMMENT_PAIR = `${SP}*(?:${BOPEN_LIT}[^${BCLOSE_INNER}\r\n:=]{1,64}${BCLOSE_LIT}`
  + `|${BOPEN_ESC}(?:\\\\u[0-9a-fA-F]{4}|[^${BCLOSE_INNER}\r\n\\\\:=]){1,64}(?:${BCLOSE_ESC}|${BCLOSE_LIT})`
  + String.raw`|\\u002[27](?:(?!\\u002[27])[^\r\n:=]){1,64}\\u002[27]`
  + String.raw`|["'` + "`"
  + String.raw`“‘„‚][^"'` + "`"
  + String.raw`“”‘’„‚\r\n:=]{1,64}["'` + "`"
  + String.raw`”’“‘])`;
const SEG_PREFIX = `(?:(?:(?:${EMPTY_PAIR}|${EMPTY_QUOTE})+`
  + `|${COMMENT_PAIR})${SP}*|(?:${DSEP_ANY})+${SP}*){0,4}`;
const SEG_CORE_GATED = SEG_PREFIX
  + String.raw`(?:\\*["'` + "`"
  + String.raw`“‘„‚])*(?!(?:${STATUS})${ALGO_BOUND})`
  // 38返工③: 值段排除弯引号/反引号同 ASCII 引号（生产者同构），
  // 防 “localhost:8983” 回溯引号前起段过值门误遮。
  + String.raw`(?=[^\s"'` + "`" + String.raw`“”‘’„‚,}\]=:：]*[A-Za-z0-9])`
  + String.raw`[^\s"'` + "`" + String.raw`“”‘’„‚,}\]]+`;
const SEG_CORE_VALUE_GATED = SEG_PREFIX
  + String.raw`(?:\\*["'` + "`"
  // 括号包算法/状态段豁免（signature <rs256> 照显，生产者同构）
  + String.raw`“‘„‚])*(?!(?:${BOPEN_LIT}|${BOPEN_ESC})?\s*(?:${ALGO}|${STATUS})${ALGO_BOUND})`
  + String.raw`(?=[^\s"'` + "`" + String.raw`“”‘’„‚,}\]=:：]*(?:\d|[A-Za-z0-9]{8}))`
  + String.raw`[^\s"'` + "`" + String.raw`“”‘’„‚,}\]]+`;
const DSEG_GATED = `${SP}*`
  + `(?:(?:${DSEP_SENT}*)${DSEP_NS}(?:${DSEP_ANY}*)${SP}*`
  + `|(?:${DSEP_SENT})+)${SEG_CORE_GATED}`;
const DSEG_VALUE_GATED = `${SP}*`
  + `(?:(?:${DSEP_SENT}*)(?:${DSEP_NS}|${JOINER})`
  + `(?:(?:${DSEP_ANY}|${JOINER})*)${SP}*`
  + `|(?:${DSEP_SENT})+)${SEG_CORE_VALUE_GATED}`;
const ESEG_GATED = `${SP}*(?:(?:${EMPTY_PAIR}|${EMPTY_QUOTE})+)${SP}*`
  + SEG_CORE_GATED;
const ESEG_VALUE_GATED = `${SP}*(?:(?:${EMPTY_PAIR}|${EMPTY_QUOTE})+)${SP}*`
  + SEG_CORE_VALUE_GATED;
const WSEG_LONG_GATED = `${SP}*(?:${JOINER})+${SP}*`
  + String.raw`(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))(?=[A-Za-z0-9_.\-]*\d)[A-Za-z0-9_.\-]+`;
// base64/长串门 scheme 粘连开形（basic|本体/basic<>本体/
// negotiate@本体/token|长串，各本体门不变 basic-auth 照显）。
// 36返工E: 注释括号/引号段后紧跟门值整段遮（生产者同构）。
// 36返工2E: 注释段连排+段后空格再接门值（生产者同构）。
const CSEG_GATED = `(?:${COMMENT_PAIR}){1,4}${SP}*` + SEG_CORE_GATED;
const CSEG_VALUE_GATED = `(?:${COMMENT_PAIR}){1,4}${SP}*`
  + SEG_CORE_VALUE_GATED;
const QSEG_VALUE_GATED = `${SP}*(?:`
  + String.raw`\\u002[27](?=(?:(?!\\u002[27])[^\r\n])*(?:\d|[A-Za-z0-9]{8}))`
  + String.raw`(?![ \t]*(?:${ALGO}|${STATUS})(?=$|[ \t\r\n\\u002[27]))`
  + String.raw`(?:(?!\\u002[27])[^\r\n])*(?:\\u002[27])?`
  + String.raw`|\\*["'` + "`"
  + String.raw`“‘„‚](?=(?:\\(?!["'` + "`" + String.raw`])|[^"'` + "`"
  + String.raw`“”‘’„‚\\])*(?:\d|[A-Za-z0-9]{8}))`
  + String.raw`(?![ \t]*(?:${ALGO}|${STATUS})(?=$|[ \t\r\n"'` + "`"
  + String.raw`”’“‘]|\\+["'` + "`" + String.raw`”’]))(?:\\(?!["'` + "`" + String.raw`])|[^"'` + "`"
  + String.raw`“”‘’„‚\\])*(?:\\*["'` + "`"
  + String.raw`”’“‘])?)`
  + String.raw`(?:\\u002[27]|\\*["'` + "`"
  + String.raw`”’])?[A-Za-z0-9_-]*`;
const STICK_OPENER = `${SP}*(?:${QOPEN}|${BOPEN_LIT}|${BOPEN_ESC}`
  + `|${SL_STICK}|${DSEP_ANY}|${JOINER}|(?:(?:${COMMENT_PAIR}){1,4})`
  + `|(?:(?:${EMPTY_PAIR}|${EMPTY_QUOTE})+))${SP}*`;
// 返工（刑部conditional）：值义尾段扩 salt/plaintext/code/data/
// text/string/content（元数据尾段 count/policy/type/name/length/
// enabled/file 等照显）；分隔切段首段敏感+值义尾段、credentials/
// creds 复数、otpCode 类、apisecret 同族策展、saltValue/hashValue
// 同批闭，与生产者同口径（详生产者注释）。
const TAIL_WORD = ["value", "hash", "digest", "salt", "plaintext",
  "code", "data", "text", "string", "content"].map(fw).join("|");
const FIRST_SEG = ["token", "secret", "password", "passwd",
  "credential", "credentials", "creds", "auth", "session", "otp",
  "totp", "mfa", "verification", "salt", "hash", "jwt",
  "signature", "hmac", "passphrase", "dsn"].map(fw).join("|");
const LETTER = String.raw`(?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|`
  + LETTER_ESC + `)`;
const ALNUM_FW = String.raw`(?:[A-Za-z0-9\uff21-\uff3a\uff41-\uff5a\uff10-\uff19]|`
  + LETTER_ESC + `)`;
const LOWER_RUN = String.raw`(?:[a-z\uff41-\uff5a0-9\uff10-\uff19]|`
  + LOWER_ESC + `)*`;
const UPPER_CH = String.raw`(?:[A-Z\uff21-\uff3a]|` + UPPER_ESC + `)`;
// 返工2（刑部复审conditional）：切段分隔扩 [._/-]+转义分隔
// \u005f/\u002d/\u002e/\u002f，全量自查确证同漏的空格/冒号
// 粘连/反斜杠/全角点斜杠/双分隔/前缀段同批闭——切段分隔=
// 标点/空格运行（不含 =/＝、字母数字、中文），含全角标点与
// \uXXXX 转义标点，锚定敏感首段+值义尾段+键值分隔才遮；
// token.count/password.policy/app.version/config.file/
// .env.example/id_rsa.pub//host/path/https://host/@user
// 照显，与生产者同口径。
const SEPUNIT = String.raw`(?:[ \t\u00a0\u3000-\u3002\u00b7\u2022\u2013\u2014\u2018\u2019\u201c\u201d\u2026\x21-\x2f\x3a-\x3c\x3e-\x40\x5b-\x60\x7b-\x7e\uff01-\uff0f\uff1a-\uff1c\uff1e-\uff20\uff3b-\uff40\uff5b-\uff65` + clsInner(DSEP_BASE) + SEP_RANGE_INNER + String.raw`]|\\u(?:00(?:2[0-9a-f]|3[abce-f]|40|5[b-f]|60|7[b-e]|a0|b7)|ff(?:0[1-9a-f]|1[abce-f]|20|3[b-f]|40|5[b-f]|6[0-5])|300[0-2]|201[3489cd]|202[26]))`;
const SEGCH = `(?:${SEPUNIT})+`;
// 分隔复合+全小写策展（i旗正则内）：session_token/secret-key/
// auth_token_value/sessiontoken/appsecret；public_key照显。
const KEY_PREFIX = ["api", "access", "secret", "private", "auth",
  "encryption", "signing", "master", "session", "client", "app",
  "shared", "user", "db", "token", "credential", "password",
  "service", "account", "ssh", "gpg", "pgp", "jwt", "oauth",
  "bearer", "csrf", "refresh", "license", "activation", "product",
  "hmac", "signature", "passphrase",
  "registration", "credentials", "otp", "totp", "mfa",
  "verification", "database", "connection", "conn",
  "dsn"].map(fw).join("|");
const COMPOUND_KEY_I =
  `(?:${LETTER}${ALNUM_FW}*${SEGCH})*(?:${KEY_PREFIX})${SEGCH}${fw("key")}`
  + `(?:${SEGCH}(?:${TAIL_WORD}))*`
  + `|(?!${fw("public")}${SEGCH})${LETTER}${ALNUM_FW}*`
  + `(?:${SEGCH}${ALNUM_FW}+)*${SEGCH}`
  + `(?:${["token", "secret", "password", "passwd", "credential",
    "credentials", "creds", "auth", "jwt", "signature", "hmac",
    "passphrase", "database-url", "connection-string", "dsn",
    "db-url", "conn-string", "dsn-url",
    "database-dsn"].map(fw).join("|")})`
  + `(?:${SEGCH}(?:${TAIL_WORD}))*`
  + `|(?:${FIRST_SEG})(?:${SEGCH}(?:${TAIL_WORD}))+`
  + `|(?:${["pass", "verify"].map(fw).join("|")})${SEGCH}${fw("code")}`
  + `|(?:${["sessiontoken", "authtoken", "secrettoken", "bearertoken",
    "csrftoken", "appsecret", "sharedsecret", "secretkey", "accesskey",
    "authkey", "masterkey", "encryptionkey", "signingkey",
    "userpassword", "dbpassword", "passwordhash", "tokenvalue",
    "apisecret", "authsecret", "jwtsecret", "totpsecret", "otpsecret",
    "webhooksecret", "signingsecret", "encryptionsecret",
    "mastersecret", "usersecret", "dbsecret", "secretvalue",
    "passwordvalue", "tokenhash", "secrethash", "authvalue",
    "sessionvalue", "credentialvalue", "credentialsvalue",
    "passwordsalt", "tokensalt", "secretsalt", "saltvalue",
    "hashvalue", "apitoken", "usertoken", "clienttoken",
    "servicetoken", "accounttoken", "adminpassword", "loginpassword",
    "masterpassword", "apppassword", "accountpassword", "sessionkey",
    "sshkey", "gpgkey", "pgpkey", "licensekey", "productkey",
    "activationkey", "usercredentials", "apicredentials",
    "apisecretkey", "otpcode", "totpcode", "mfacode",
    "verificationcode", "verifycode", "databaseurl",
    "connectionstring", "privatekey"].map(fw).join("|")})`;
// camel复合须大小写敏感（i旗会使大写门失效误伤monkey/keyboard，
// 生产者用(?-i:)作用域，前端另设无i旗正则同口径）：
// sessionToken/secretKey/SessionToken/tokenValue/passwordHash；
// tokenCount/secretCount/passwordPolicy/monkey/publicKey照显。
const SENS_SUFFIX_CAP = ["Token", "Secret", "Password", "Passwd",
  "Credential", "Credentials", "Creds", "Key", "Auth", "Signature",
  "Passphrase", "Jwt", "Hmac", "Dsn"].map(fwcap).join("|");
const TAIL_WORD_CAP = ["Value", "Hash", "Digest", "Salt", "Plaintext",
  "Code", "Data", "Text", "String", "Content"].map(fwcap).join("|");
const CAMEL_KEY =
  `(?!${fw("public")}${fwcap("Key")})${LETTER}${LOWER_RUN}`
  + `(?:${UPPER_CH}${LOWER_RUN})*?`
  + `(?:${SENS_SUFFIX_CAP})(?:(?:${TAIL_WORD_CAP}))*`
  + `|(?:${["token", "secret", "password", "passwd", "auth",
    "credential", "credentials", "creds", "session", "otp", "totp",
    "mfa", "verification", "salt", "hash", "jwt", "signature",
    "hmac", "passphrase"].map(fw).join("|")})`
  + `(?:(?:${TAIL_WORD_CAP}))+`
  + `|(?:${["pass", "verify"].map(fw).join("|")})${fwcap("Code")}`
  // 加速学习36④: databaseUrl/connectionString camel 特例
  // （不扩 *Url/*String 后缀，callbackUrl/redirectUrl 照显）
  + `|${fw("database")}${fwcap("Url")}`
  + `|${fw("connection")}${fwcap("String")}`
  + `|${fw("dsn")}${fwcap("Url")}|${fw("db")}${fwcap("Url")}`
  + `|${fw("conn")}${fwcap("String")}`
  + `|${fw("database")}${fwcap("Dsn")}`;
// 38返工3值门对齐: 定位/标识类完整键 (db_url/databaseUrl/
// connectionString/dsn/sessionId/sid) =primary/=enabled/
// localhost:端口 照显 (db_url=localhost:5432/sessionId=primary
// 原无条件凭据键过遮); 脏值/primaryXYZ/localhostXYZ 仍遮,
// 凭据材料键 (token/password/apiKey/privateKey) 无条件不变,
// 生产者同构。
const LOCATOR_KEY = `(?:(?:${["database", "db", "connection",
    "conn", "dsn"].map(fw).join("|")})(?:${SEGCH})?`
  + `(?:${["url", "uri", "string", "str", "dsn", "connection"]
      .map(fw).join("|")})`
  + `(?:(?:${SEGCH})?(?:${["string", "str", "url"]
      .map(fw).join("|")}))?`
  + `|${fw("session")}(?:${SEGCH})?${fw("id")}|${fw("sid")}`
  + `|${fw("dsn")})`;
const LOCATOR_KV_GUARD = `(?!(?:${LOCATOR_KEY})`
  + String.raw`(?:(?:\\*["'“”‘’` + "`"
  + String.raw`])?\s*(?:[:=：＝])\s*(?:\\*["'“”‘’` + "`"
  + String.raw`])?|(?:\\*["'“‘„‚` + "`" + String.raw`]))`
  + `(?:${fw("primary")}|${STATUS})(?![A-Za-z0-9]))`;
const CAMEL_KV_RE = new RegExp(
  `${BND}${LOCATOR_KV_GUARD}(?:${CAMEL_KEY})(?:(?:${SEGCH})?${Q}${SP}*(?:${SEP}${SP}*)+${Q}?`
  + String.raw`[^\s"',}\]]+`
  // 加速学习35②: camel 键无分隔引号/括号粘连 sessionToken"值"
  + `|${QSEG_GATED}|${BSEG_VALUE_GATED}|${SSEG_VALUE_GATED}`
  + `|${DSEG_VALUE_GATED}|${ESEG_VALUE_GATED}`
  + `|${CSEG_VALUE_GATED})`, "u");
// 36返工H camel 复数值门键（sessionTokens=值 遮/=enabled 照显，
// 大小写敏感单独无 i 旗，生产者 (?-i:) 同口径）。
const GATED_SEG = `(?:(?:${SP}*${Q}${SP}*${SEP})+${SP}*${SEG_CORE_VALUE_GATED}`
  + `|${SP}+${SEG_CORE_VALUE_GATED}|${DSEG_VALUE_GATED}`
  + `|${ESEG_VALUE_GATED}|${BSEG_VALUE_GATED}|${SSEG_VALUE_GATED}`
  + `|${QSEG_VALUE_GATED}|${CSEG_VALUE_GATED}|${WSEG_LONG_GATED})`;
// 36返工3H: camel 复数尾段生成式扩 Url/Uri（callbackUrls
// 走值门 =primary 照显，生产者同口径）。
const GATED_SUFFIX_CAP = `${SENS_SUFFIX_CAP}|`
  + ["Url", "Uri"].map(fwcap).join("|");
const GATED_CAMEL_RE = new RegExp(
  `${BND}(?:(?!${fw("public")}${fwcap("Key")})${LETTER}${LOWER_RUN}`
  + `(?:${UPPER_CH}${LOWER_RUN})*?(?:${GATED_SUFFIX_CAP})${fw("s")}`
  + `(?:(?:${TAIL_WORD_CAP}))*)${GATED_SEG}`, "u");
// 36返工3H: 值门键生成式（生产者同构）——词干/前缀×头段×
// 尾段（Values/Headers/Urls/List/Array…）×复数尾 s/es，段间
// 分隔可有可无，服务名×url/uri/connection/conn/dsn 组合生成；
// 值门不变（=primary/=enabled 照显），callbackUrl/redirectUrl
// 不生成，通用前缀只接凭据头段（userId/accountId 不生成）。
// 加速学习37①②③: 尾段扩 id（tokenIds/secretIds/apiKeyIds/
// credentialIds/authIds 同生成，=primary/=enabled 照显，通用
// camel 复数尾段不扩 Id 防 userIds/deviceIds 误伤）；通用前缀
// 扩 id/oidc 只接凭据头段（id_token_values/idTokenValues 同
// 生成，idUrl/idHeader/idValue 不生成）；服务名扩 solr/
// memcache/rabbit/s3/gcs（×url/uri/connection/conn/dsn 同
// 生成，=primary/=enabled/localhost:端口照显，solrCore/
// rabbitQueue/s3Bucket 不生成），与生产者同口径。
// 值门键 JSON 引号键形同认（"tokenIds":"值" 遮/"primary"
// 照显，全值门键同病同修，生产者同口径）。
const GATED_STEM_WORDS = ["signature", "jwt", "hmac", "passphrase",
  "token", "secret", "password", "passwd", "session", "cookie",
  "dsn", "otp", "totp", "passcode", "authorization",
  "authentication", "credential", "credentials", "creds",
  "auth"];
const GATED_STEM = GATED_STEM_WORDS.map(fw).join("|");
const GATED_PREFIX_WORDS = ["access", "api", "csrf", "bearer",
  "refresh", "database", "connection", "conn", "db", "private",
  "client", "signing", "encryption", "webhook", "oauth",
  "salt", "hash", "verification", "mfa"];
const GATED_PREFIX = GATED_PREFIX_WORDS.map(fw).join("|");
const GATED_PREFIX2_WORDS = ["user", "account", "service", "admin",
  "login", "master", "app", "shared", "license", "product",
  "activation", "ssh", "gpg", "pgp", "id", "oidc"];
const GATED_PREFIX2 = GATED_PREFIX2_WORDS.map(fw).join("|");
const GATED_HEAD_WORDS = ["token", "secret", "password", "passwd",
  "cookie", "header", "signature", "value", "key", "auth",
  "credential", "credentials", "session", "url", "uri",
  "string", "str", "conn", "connection", "dsn", "hash", "salt",
  "code", "authenticate", "authorization", "passphrase", "jwt",
  "hmac", "otp", "totp", "passcode"];
const GATED_HEAD = GATED_HEAD_WORDS.map(fw).join("|");
const GATED_HEAD2_WORDS = ["token", "secret", "password", "passwd",
  "credential", "credentials", "key", "auth", "session",
  "cookie", "passphrase", "signature", "hash", "salt", "code"];
const GATED_HEAD2 = GATED_HEAD2_WORDS.map(fw).join("|");
const capLit = (w: string): string =>
  w.charAt(0).toUpperCase() + w.slice(1);
const GATED_SERVICE_WORDS = ["redis", "postgres", "postgresql",
  "mysql", "mariadb", "mongodb", "mongo", "sqlite", "oracle",
  "elasticsearch", "elastic", "jdbc", "amqp", "cache", "queue",
  "broker", "kafka", "rabbitmq", "memcached", "cassandra",
  "mssql", "sqlserver", "cockroachdb", "clickhouse",
  "snowflake", "dynamodb", "influxdb", "neo4j", "couchdb",
  "arangodb", "etcd", "zookeeper", "nats", "pulsar",
  "activemq", "smtp", "ldap", "ftp", "supabase", "firestore",
  "turso", "pg", "solr", "memcache", "rabbit", "s3",
  "gcs"];
const GATED_SERVICE = GATED_SERVICE_WORDS.map(fw).join("|");
const GATED_SUFFIX_WORDS = ["value", "header", "url", "uri", "string",
  "str", "token", "cookie", "signature", "hash", "salt",
  "connection", "conn", "dsn", "auth", "secret", "password",
  "key", "session", "credential", "code", "passphrase", "jwt",
  "hmac", "list", "array", "set", "map", "items",
  "entries", "id"];
const GATED_SUFFIX = GATED_SUFFIX_WORDS.map(fw).join("|");
// 加速学习38: 任意词后缀/键前置段/服务名前缀段生成式扩（37残余
// 可闭项，生产者同构）——值门不变，元数据尾段排除
// （tokenIdsCount=3/sessionTimeout=3600 照显），任意段有界防
// 回溯；任意段分隔只认 _ . -（宽标点类会把 JSON 引号冒号吃成
// 段分隔误遮 solr_url":"localhost，生产者同口径）。
const META_WORDS = ["count", "total", "size", "length", "type",
  "status", "state", "version", "mode", "policy", "name",
  "enabled", "file", "expiry", "expires", "age", "ttl", "limit",
  "offset", "index", "timeout", "format", "scope", "scheme",
  "algorithm", "provider", "issuer", "audience", "store",
  "backend", "interval"];
const META = META_WORDS.map(fw).join("|");
const META_CAP = META_WORDS.map(fwcap).join("|");
const ARB_SEP = String.raw`(?:[_.\-＿．－]`
  + String.raw`|\\u(?:005[fF]|002[deDE]|ff3[fF]|ff0[deDE]))+`;
const ARB_SEG = `${ARB_SEP}(?!(?:${META})`
  + String.raw`(?![A-Za-z\uff21-\uff3a\uff41-\uff5a]))`
  + `${LETTER}${ALNUM_FW}*`;
const CAP_ARB = `(?!(?:${META_CAP})`
  + String.raw`(?![a-z\uff41-\uff5a]))`
  + `${UPPER_CH}${LOWER_RUN}`;
// 38返工3全大写段: EXTRA/CLOUD/CLUSTER 类段 (Upper{2,}+
// LowerRun, 元数据全大写 COUNT/STATUS 同排除); 元数据段
// 字面表紧凑防 fw 展开在多段生成式重复致编译膨胀, 全角/
// 转义元数据段按非元数据安全侧遮, 生产者同构。
const META_CAP_LIT = [...META_WORDS.map(capLit),
  ...META_WORDS.map((w) => w.toUpperCase())].join("|");
const META_LIT = META_WORDS.join("|");
const CAPS_ARB = `(?!(?:${META_CAP_LIT})`
  + String.raw`(?![a-z\uff41-\uff5a]))`
  + `${UPPER_CH}{2,}${LOWER_RUN}`;
const CAPS_ANY = `${UPPER_CH}{2,}${LOWER_RUN}`;
// 38返工①②: 任意段链改「中间段任意、仅尾段非元数据」，总段
// 数仍 1-3；尾段后禁再接元数据段防短链误吃
// token_extra_count=3/tokenIdsExtraCount=3。Cap 段容可选
// 数字（tokens2Extra/tokenIdsExtra2Backup，全角同口径），
// 混合链容分隔/Cap 混排（tokenIdsCount_extra），生产者同构。
const ARB_SEG_ANY = `${ARB_SEP}${LETTER}${ALNUM_FW}*`;
const META_NEXT = String.raw`(?!(?:[0-9\uff10-\uff19]*(?:${META_CAP})`
  + String.raw`(?![a-z\uff41-\uff5a])|${ARB_SEP}(?:${META})`
  + String.raw`(?![A-Za-z\uff21-\uff3a\uff41-\uff5a])))`;
const ARB_CHAIN = `(?:(?:${ARB_SEG_ANY}){0,2}${ARB_SEG}${META_NEXT})`;
const CAP_SEG_ANY = String.raw`[0-9\uff10-\uff19]*(?:${CAPS_ANY}|${UPPER_CH}${LOWER_RUN})`;
const CAP_SEG_FINAL = String.raw`[0-9\uff10-\uff19]*(?:${CAPS_ARB}|${CAP_ARB})`;
const CAP_CHAIN = `(?:(?:${CAP_SEG_ANY}){0,2}${CAP_SEG_FINAL}${META_NEXT})`;
const MIXED_CHAIN = `(?:(?:${ARB_SEG_ANY}|${CAP_SEG_ANY}){0,2}`
  + `(?:${ARB_SEG}|${CAP_SEG_FINAL})${META_NEXT})`;
// 38返工: 结构键+正常值守卫（生产者 _NORMAL_KV_GUARD 同构）——
// 段内数字/长段让值段或粘连长串把结构键余段当值吃
// （token_extra2=primary/tokenIds2Count=3 原误遮）；键尾
// 元数据+数值/状态/primary 或任意键尾+primary/状态/
// localhost:端口 整形照显，任意键尾+数值仍遮。38返工2③:
// 去键内数字/>=8连续字母数字前置条件——solr_url 类短键引号
// 键值状态形仍被引号值段回吃（`solr_url`=localhost:8983 及
// 直/双引号同形原过遮），生产者同构。
const KEYCLS = String.raw`[A-Za-z0-9_.\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19\uff3f\uff0e\uff0d]`;
const NORMAL_KV_GUARD = `(?!(?:${KEYCLS}*?(?:[._\-＿．－](?:${META})|(?:${META_CAP}))`
  + String.raw`[0-9\uff10-\uff19]*(?:\\*["'“”‘’` + "`" + String.raw`])?\s*(?:[:=：＝])\s*`
  + String.raw`(?:\\*["'“”‘’` + "`" + String.raw`])?`
  + `(?:[0-9\uff10-\uff19]+|${fw("primary")}|${STATUS})(?![A-Za-z0-9])`
  + `|${KEYCLS}+` + String.raw`(?:\\*["'“”‘’` + "`" + String.raw`])?\s*(?:[:=：＝])\s*`
  + String.raw`(?:\\*["'“”‘’` + "`" + String.raw`])?`
  + `(?:${fw("primary")}|${STATUS})(?![A-Za-z0-9])))`;
const PREFIX_SEG = `(?:(?:${LETTER}${ALNUM_FW}*)${ARB_SEP}){1,3}`;
const SEGOPT = `(?:${SEGCH})?`;
const PLURAL = `(?:${fw("es")}|${fw("s")})?`;
// www/proxy-authenticate 分隔形空格裸值照显既有口径，单独走
// 无空格段值门（生产者同构）。
const GATED_CORE_WWWSEG = `(?:${["www", "proxy"].map(fw).join("|")})`
  + `${SEGCH}${fw("authenticate")}`;
// 38服务名前缀段: solrcloud_url/solr_cloud_url/solrCloudUrl/
// rediscluster_url 再接 url 头段；solrCore 不生成照显不变。
// 38返工2①: 中间段补非元数据 Cap 段（solrCloudUrlExtra/
// redisCluster2UrlCountExtra/solr2CloudUrlExtra +任意后缀链，
// Cap 段尾数字入 LOWER_RUN）；元数据 Cap 段排除保
// solrCountUrlExtra 残余口径。iu 正则无 (?-i:)，Cap 类在
// i 旗 gated 键内大小写不敏感与既有小写中间段同宽，camel
// 无 i 旗正则内严格 Cap，正常形亲核见返工2报告，生产者同构。
// 38返工3选A扩修: 服务中间段 1-2 段（至少一段非元数据:
// solrCloudClusterUrlExtra/solr_cloud_cluster_url_extra/
// solrCloud_clusterUrlExtra/solrcloudClusterUrlExtra/
// solrCountCloudUrlExtra/solrCloudCountUrlExtra 同遮；单段
// 元数据 solrCountUrlExtra/solr_count_url 残余照显不变），
// 段形含小写粘连/Cap/全大写/分隔混排；头段扩 endpoint/host
// （solrEndpointExtra/solrCloudHostExtra 同遮，服务锚定，
// callbackEndpointExtra/homepageEndpoint 不生成照显），
// 生产者同构。iu 正则 Cap 类大小写不敏感与既有同宽。
const ARB_META_SEG = `${ARB_SEP}(?:${META_LIT})`
  + String.raw`(?![A-Za-z\uff21-\uff3a\uff41-\uff5a])`
  + `${ALNUM_FW}*`;
const CAP_META_SEG = `(?:${META_CAP_LIT})`
  + String.raw`(?![a-z\uff41-\uff5a])` + LOWER_RUN;
const MID_CAP_ARB = `(?!(?:${META_CAP_LIT})`
  + String.raw`(?![a-z\uff41-\uff5a]))`
  + `${UPPER_CH}${LOWER_RUN}`;
const MID_ARB_SEG = `${ARB_SEP}(?!(?:${META_LIT})`
  + String.raw`(?![A-Za-z\uff21-\uff3a\uff41-\uff5a]))`
  + `${LETTER}${ALNUM_FW}*`;
const MID_SEG = String.raw`(?:[a-z\uff41-\uff5a][a-z0-9\uff41-\uff5a\uff10-\uff19]*|${CAPS_ARB}|${MID_CAP_ARB}|${MID_ARB_SEG})`;
const MID_META_SEG = `(?:${CAP_META_SEG}|${ARB_META_SEG})`;
const SERVICE_MIDDLE = `(?:${MID_SEG}(?:${MID_SEG}|${MID_META_SEG})?`
  + `|${MID_META_SEG}${MID_SEG})`;
const SERVICE_HEAD_WORDS = ["url", "uri", "connection", "conn",
  "dsn", "endpoint", "host"];
const GATED_SERVICE_CORE = `(?:${GATED_SERVICE})[0-9\uff10-\uff19]*`
  + `(?:${SERVICE_MIDDLE})?`
  + `${SEGOPT}(?:${SERVICE_HEAD_WORDS.map(fw).join("|")})`;
// 38返工3小写/全大写粘连前置服务（mysolrUrlExtra/mysolrUrl
// 基底/MYSOLRUrlExtra，camel 前置分支单处盖任意段链可选形；
// xtokenIds 粘连词干照显口径不扩，生产者同构）。
const GATED_GLUED_SERVICE =
  String.raw`(?:[a-z\uff41-\uff5a][a-z0-9\uff41-\uff5a\uff10-\uff19]*?|[A-Z\uff21-\uff3a]{2,}?)`
  + GATED_SERVICE_CORE;
const GATED_CORE = `(?:${["www", "proxy"].map(fw).join("|")})`
  + `${SEGOPT}${fw("authorization")}`
  + `|(?:${["www", "proxy"].map(fw).join("|")})${fw("authenticate")}`
  + `|${fw("set")}${SEGOPT}${fw("cookie")}`
  + `|${fw("session")}${SEGOPT}${fw("id")}`
  // 38返工2②: 词干/前缀与头段间容可选数字串全角同口径
  // （token2Ids/secret2Values/api2Key/db2Urls/token2_ids/
  // token_2_ids +任意后缀链双端同遮；token2IdsCount=3/
  // secret2ValuesCount=3 元数据尾与 =primary 值门照显，
  // user2IdsExtra 非词干/头段不生成，生产者同构）。
  + String.raw`|(?:${GATED_STEM})[0-9\uff10-\uff19]*(?:${SEGOPT}[0-9\uff10-\uff19]*(?:${GATED_HEAD}))?`
  + String.raw`|(?:${GATED_PREFIX})[0-9\uff10-\uff19]*${SEGOPT}[0-9\uff10-\uff19]*(?:${GATED_HEAD})`
  + String.raw`|(?:${GATED_PREFIX2})[0-9\uff10-\uff19]*${SEGOPT}[0-9\uff10-\uff19]*(?:${GATED_HEAD2})`
  + `|${GATED_SERVICE_CORE}`;
// 37返工②: 尾段不设上限（三/四/五尾段同遮，=primary 照显，
// 性能压测见返工报告，生产者同口径）。
const gatedKey = (core: string): string => `(?:${core})${PLURAL}`
  + `(?:${SEGOPT}(?:${GATED_SUFFIX})${PLURAL}){0,}${PLURAL}`;
const GATED_KEY = gatedKey(GATED_CORE);
const GATED_KEY_WWWSEG = gatedKey(GATED_CORE_WWWSEG);
// 38任意词后缀 camel 形基底（复数/带尾段/服务 url 键 + Cap 任意
// 段，tokenIdsExtra/solrUrlExtra；裸词干 camel 后缀不扩，
// sessionTimeout 照显、tokenExtra 维持残余）与 camel 前置段
// （prodSolrUrl/myTokenIds，homepageUrl/callbackUrl 不生成），
// 大小写敏感单独无 i 旗正则，生产者 (?-i:) 同口径。
const GATED_KEY_PLURAL = `(?:${GATED_CORE})`
  + `(?:${fw("es")}|${fw("s")})`
  + `(?:${SEGOPT}(?:${GATED_SUFFIX})${PLURAL}){0,}${PLURAL}`;
const GATED_KEY_SUFFIXED = `(?:${GATED_CORE})${PLURAL}`
  + `(?:${SEGOPT}(?:${GATED_SUFFIX})${PLURAL}){1,}${PLURAL}`;
// 38返工2②同病: 裸词干+数字+任意段链（token2Extra/
// password2CountExtra/token2CountExtra）与裸词干+元数据段+
// 数字+任意段链（tokenCount2Extra）——数字为必需条件，裸
// 词干 camel 任意后缀 tokenExtra/tokenCountExtra 残余照显
// 不变；元数据尾与值门照显，生产者同构。
const GATED_CAMEL_DIGIT = String.raw`(?:(?:${GATED_STEM})[0-9\uff10-\uff19]+`
  + String.raw`|(?:${GATED_STEM})(?:${META_CAP})${PLURAL}[0-9\uff10-\uff19]+)`;
// 38返工3单数完整键+任意段: 前缀/通用前缀/词干+头段完整键
// （apiKeyExtra/api2KeyExtra/dbUrlExtra/dbUrl2Extra/
// private2KeyExtra/secretKeyExtra/tokenIdExtra/
// sessionIdExtra/setCookieExtra）+任意段链1-3同遮；裸词干
// tokenExtra/tokenCountExtra 残余、元数据尾 apiKeyCount=3、
// 值门照显不变；通用前缀只接凭据头段保 userIdExtra/
// clientIdExtra 照显，生产者同构。
const GATED_KEY_SINGULAR = String.raw`(?:(?:${GATED_PREFIX})[0-9\uff10-\uff19]*${SEGOPT}[0-9\uff10-\uff19]*(?:${GATED_HEAD})`
  + String.raw`|(?:${GATED_PREFIX2})[0-9\uff10-\uff19]*${SEGOPT}[0-9\uff10-\uff19]*(?:${GATED_HEAD2})`
  + String.raw`|(?:${GATED_STEM})[0-9\uff10-\uff19]*${SEGOPT}[0-9\uff10-\uff19]*(?:${GATED_HEAD}|${fw("id")})`
  + `|${fw("set")}${SEGOPT}${fw("cookie")}`
  + `|${fw("session")}${SEGOPT}${fw("id")})`;
const GATED_CAMEL_SUFFIX = `(?:(?:${GATED_KEY_PLURAL})`
  + `|(?:${GATED_KEY_SUFFIXED})`
  + `|(?:${GATED_SERVICE_CORE})${PLURAL}`
  + `|${GATED_KEY_SINGULAR}`
  + `|${GATED_CAMEL_DIGIT})`
  + `${MIXED_CHAIN}`;
// 38返工①同病: camel 前置基底后容任意段链
// （prodSecretValuesCountExtra/prodSolrUrlStatusExtra），
// 前置+裸词干+任意段链（prodTokenExtra/prodTokenCountExtra，
// 元数据尾 prodTokenCount=3 照显）；服务名裸段不扩。
const GATED_CAMEL_PREFIX = `${LETTER}${LOWER_RUN}`
  + `(?:${UPPER_CH}${LOWER_RUN})*?`
  // 38返工2①: camel 前置服务分支补可选非元数据中间 Cap 段
  // （prodSolrCloudUrlExtra/myRedisClusterUrlExtra，段前/段
  // 尾数字同容；prodSolrCountUrlExtra 残余、prodCallbackUrl/
  // homepageUrl 非服务名不生成照显，生产者同构）。
  // 38返工3: camel 前置服务中间段1-2段/头段扩 Endpoint/Host
  // （prodSolrCloudClusterUrlExtra/prodSolrCloudEndpointExtra，
  // 单段元数据残余不变），单数完整键 Cap 形字面表紧凑
  // （prodApiKeyExtra/prodDbUrlExtra/prodPrivate2KeyExtra/
  // prodTokenIdExtra/prodSetCookieExtra，prodUserIdExtra
  // 照显；全角/转义形由单数完整键 fw 基底盖），生产者同构。
  + String.raw`(?:(?:(?:${GATED_SERVICE_WORDS.map(fwcap).join("|")})[0-9\uff10-\uff19]*(?:${SERVICE_MIDDLE})?`
  + `(?:${SERVICE_HEAD_WORDS.map(fwcap).join("|")})`
  + `|(?:(?:${[...GATED_PREFIX_WORDS.map(capLit),
      "API", "DB", "CSRF", "MFA", "OAuth"].join("|")})`
  + String.raw`[0-9\uff10-\uff19]*(?:${[...GATED_HEAD_WORDS.map(capLit), "URL", "URI", "DSN", "JWT", "HMAC", "OTP", "TOTP"].join("|")})`
  + `|(?:${[...GATED_PREFIX2_WORDS.map(capLit),
      "SSH", "GPG", "PGP", "ID", "OIDC"].join("|")})`
  + String.raw`[0-9\uff10-\uff19]*(?:${GATED_HEAD2_WORDS.map(capLit).join("|")})`
  + `|(?:${GATED_STEM_WORDS.map(capLit).join("|")})`
  + String.raw`[0-9\uff10-\uff19]*(?:Id|ID)|SetCookie)`
  + `|(?:${GATED_STEM_WORDS.map(fwcap).join("|")})`
  + `(?:(?:${GATED_SUFFIX_WORDS.map(fwcap).join("|")})`
  + `${PLURAL}){1,3}`
  + `|(?:${GATED_STEM_WORDS.map(fwcap).join("|")})`
  + `(?:${fw("es")}|${fw("s")}))`
  + `(?:${MIXED_CHAIN})?`
  + `|(?:${GATED_STEM_WORDS.map(fwcap).join("|")})`
  + `${MIXED_CHAIN}`
  + `|${GATED_GLUED_SERVICE}${PLURAL}(?:${MIXED_CHAIN})?)`;
const GATED_CAMEL2_RE = new RegExp(
  `${BND}${NORMAL_KV_GUARD}(?:${GATED_CAMEL_SUFFIX}|${GATED_CAMEL_PREFIX}`
  // 38返工①同病: 分隔前置+camel/混合任意段链
  // （prod_tokenIdsCountExtra，生产者同构）
  + `|${PREFIX_SEG}${GATED_KEY}${MIXED_CHAIN})`
  + `(?:${SEGCH}(?:${TAIL_WORD}))*${GATED_SEG}`, "u");
const GATED_SEG_NOSP = `(?:(?:${SP}*${Q}${SP}*${SEP})+${SP}*${SEG_CORE_VALUE_GATED}`
  + `|${DSEG_VALUE_GATED}|${ESEG_VALUE_GATED}`
  + `|${BSEG_VALUE_GATED}|${SSEG_VALUE_GATED}`
  + `|${QSEG_VALUE_GATED}|${CSEG_VALUE_GATED}|${WSEG_LONG_GATED})`;
// 裸Negotiate/NTLM/Token scheme（生产者 _SCHEME_BARE_RE 同形，
// base64/含数字门大小写敏感单独无i旗）：NTLM 认证失败、
// token expired/token 说明照显。
const SCHEME_BARE_RE = new RegExp(
  `${BND}(?:${fw("negotiate")}|${fw("ntlm")})`
  + `(?:${Q}(?:${SP}*${SEP})+${SP}*${Q}|${SP}+${Q}`
  + `|${STICK_OPENER}|(?=[A-Za-z0-9+/]))`
  + String.raw`(?=[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9_+/=]))`
  + String.raw`(?=[A-Za-z0-9+/]*[A-Z])(?=[A-Za-z0-9+/]*[a-z])`
  + String.raw`(?=[A-Za-z0-9+/]*\d)[A-Za-z0-9+/]+={0,2}`
  + `|${BND}${fw("token")}${SP}+`
  + String.raw`(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))`
  + String.raw`(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+`
  // Token[值] 括号粘连（引号粘连由键形 pattern 盖）
  + `|${BND}${NORMAL_KV_GUARD}${fw("token")}${STICK_OPENER}`
  + String.raw`(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))`
  + String.raw`(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+`
  // 加速学习36④: jwt 空格/无分隔长含数字串（jwt 校验失败/
  // jwt expired 照显，括号/分隔粘连由凭据键值门盖）
  + `|${BND}${fw("jwt")}(?:${SP}+`
  + String.raw`|(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))(?=[A-Za-z0-9_.\-]*\d))`
  + String.raw`(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))(?=[A-Za-z0-9_.\-]*\d)[A-Za-z0-9_.\-]+`, "u");
// 凭据键全集（i旗，生产者 _SECRET_KEY 同构）：KV 分隔形与
// 无分隔引号粘连形共用。
const SECRET_KEY_I =
  `(?:${COMPOUND_KEY_I}|${["token", "secret", "password", "passwd",
    "pwd", "session", "sid", "auth", "credential", "credentials",
    "creds", "otp", "totp", "passcode", "apikey", "jwt",
    "signature", "hmac", "passphrase", "database-url",
    "connection-string", "dsn", "dsn-url", "database-dsn",
    "db-url", "conn-string", "db-dsn", "connection-url",
    "conn-url", "database-connection-string",
    "db-connection-string"].map(fw).join("|")}`
  + `|${fw("access")}(?:${SEGCH})?${fw("token")}`
  + `|${fw("refresh")}(?:${SEGCH})?${fw("token")}`
  + `|${fw("id")}(?:${SEGCH})?${fw("token")}`
  + `|${fw("api")}(?:${SEGCH})?${fw("key")}`
  + `|${fw("client")}(?:${SEGCH})?${fw("secret")}`
  + `|${fw("session")}(?:${SEGCH})?${fw("id")}`
  + `|${fw("private")}(?:${SEGCH})?${fw("key")})`
  + `(?:${SEGCH}(?:${TAIL_WORD}))*`;
// 加速学习36④: www-authenticate/proxy-authenticate/authentication
// 入头名（www-authenticate 缺失照显，分隔/粘连形整段遮）。
const HEADER_NAME = `${fw("authorization")}|${fw("cookie")}`
  + `|${fw("set")}${SEGCH}${fw("cookie")}`
  + `|${fw("www-authenticate")}|${fw("proxy-authenticate")}`
  + `|${fw("proxy-authorization")}|${fw("authentication")}`;
const UNSANITIZED_REASON_RE = new RegExp([
  // 加速学习35③: 全角斜杠/根名路径（／home／user、/ｈｏｍｅ/user
  // 遮；中文／英文、访问／home页面、／／home／user 照显），
  // 与生产者 _HOME_RE/_ABS_PATH_RE 同口径。
  String.raw`(?<![\w/.\-\\／＼．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])(?:` + SLF + `(?:${ROOT_ALL})`
    + String.raw`(?=` + SL + String.raw`|\s|$|["',}\]，。；：）】”’])`
    + `|(?:` + SLB + `|${MIXSL})(?:${ROOT_ALL})${SL}`
    + String.raw`|[.．](?:` + SL + `|${MIXSL})(?:${ROOT_HOME})${SL}+`
    + String.raw`[^/\\／＼\s"']`
    + String.raw`|[-－]+(?:` + SL + `|${MIXSL})(?:${ROOT_HOME})${SL}+`
    + String.raw`[^/\\／＼\s"']`
    + `|${SLF}{2,}(?:${ROOT_ALL})${SLB})`,
  String.raw`["'“‘][^"'“”‘’]*` + SL + `+(?:${ROOT_ALL})${SL}`,
  String.raw`(?<![A-Za-z0-9_])(?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|`
    + LETTER_ESC + `)[:：]${SL}`,
  // 38窄豁免: 双反斜杠后接引号/反斜杠是多重转义 JSON 引号形
  // (\\"tokenIds\\":\\"primary\\") 不算 UNC 起头；真 UNC
  // \\server\share、转义 \\\\server 同遮，生产者同口径。
  String.raw`[\\＼]{2}(?=[^\s"'“”‘’\\＼,}\]])[^\s\\＼]+`,
  String.raw`(?<![\w/.\-\\／＼．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])` + MIXSL
    + String.raw`[^\s"',}\]]*[\\＼][^\s"',}\]]*(?:` + SL
    + String.raw`| +[^\s"',}\]\\＼]+[\\＼])`,
  String.raw`(?<![\w/.\-\\／＼．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])` + MIXSL
    + String.raw`[^\s"',}\]\\/／＼]+(?:` + SLF
    + String.raw`[^\s"',}\]\\/／＼]+(?: +[^\s"',}\]\\/／＼]+)?[\\＼]|[\\＼][^\s"',}\]\\/／＼]+(?: +[^\s"',}\]\\/／＼]+)?`
    + SLF + `)`,
  String.raw`[~～](?:[A-Za-z\uff21-\uff3a\uff41-\uff5a]|`
    + LETTER_ESC
    + String.raw`)[A-Za-z0-9_.\-\uff21-\uff3a\uff41-\uff5a\uff10-\uff19\uff3f\uff0e\uff0d]*`,
  String.raw`(?<![\w/.\-／．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])[~～][^/\s\\／＼]*` + SL,
  // 加速学习32返工（刑部conditional随批修）：数字 tilde
  // 分支无前置断言与生产者 _TILDE_PATH_RE 同口径，
  // a~30/path、x~30/path 遮蔽（原前端前置词字符断言
  // 照显、生产者遮）；~30秒/1~2/~30 无分隔照显不变，
  // 比例1~2/3 与生产者同遮属安全侧。
  // 加速学习33（32 explore 双端差形对齐，安全侧）：数字
  // tilde 分支扩 Unicode Nd 与词类（~٣٠/path、a~٣٠/path、
  // ~３０/path 遮蔽，与生产者 ~\d[\w.\-]* 同口径；
  // ~٣٠秒/a~٣٠秒/~٣٠ 无分隔照显）；补 ~[/\\] 无断言分支
  // 对齐生产者 ~(?=[/\\])（a~/path 双端遮）；authorization/
  // cookie 头后键值触发类扩 Unicode 词类（中文键=值、
  // éé=值遮蔽，与生产者 [\w.\-]+= 同口径，authorization
  // failed/cookie 校验失败/中文键无等号照显）。\p 须 u 旗，
  // 本正则 flags 改 iu（\w/\d/\b 仍 ASCII 口径不变）。
  String.raw`[~～][\p{Nd}][\p{L}\p{N}_.\-]*` + SL,
  String.raw`[~～]` + SL,
  String.raw`(?<![\w/.\-／．－\uff21-\uff3a\uff41-\uff5a\uff10-\uff19])[.．]{2}` + SL,
  // 加速学习34：authorization/cookie头名与scheme全角类、引号/
  // 分隔/空格转义容错（生产者 _AUTH_HEADER_RE 同口径）；
  // authorization 校验失败/cookie 校验失败照显。
  `${BND}(?:${HEADER_NAME})${Q}${SP}*(?:(?:${SEP}${SP}*)+|${SP}+(?=(?:${["basic", "bearer", "digest", "negotiate", "ntlm", "token", "jwt"].map(fw).join("|")})(?![A-Za-z0-9_])|\\\\u002[27]|\\\\?["'` + "`" + String.raw`“‘]|[\p{L}\p{N}_.\-\uff3f]+[=＝]))`,
  // 加速学习35②同族: 头名无分隔引号/括号粘连
  `${BND}(?:${HEADER_NAME})(?:${QSEG_GATED}|${BSEG_GATED}|${SSEG_GATED}|${DSEG_GATED}|${ESEG_GATED}|${CSEG_GATED}|${WSEG_LONG_GATED})`,
  // 加速学习33返工2（刑部复审conditional）：bearer 两侧空格
  // 分隔形（bearer ： 值/bearer : 值/bearer = 值）生产者原
  // \s+ 分支先吃空格、值类吃分隔符留真值尾；双端分隔调序
  // 标点分支在前，勿用 \s*[:：=＝]?\s*（误吃 bearer值
  // 无分隔词尾）。bearer 纯空格分支加值含 ASCII 字母数字门
  // （bearer 校验失败纯中文正常句照显，标点分隔 bearer ： 值
  // 纯值照遮）；basic 同调序（base64 门不变）。token/
  // authorization 分隔本为 \s*[:：=＝]\s* 两侧空格成立。
  // 加速学习33返工3（刑部终复核conditional）：bearer/basic
  // 引号值双端漏遮，值前加 ["']? 对齐 token 分支，纯空格
  // ASCII 门同步跳引号（bearer "校验失败" 照显），键后引号
  // 容错（"bearer": "值"）；分隔类改 [:：=＝]+ 吃双分隔符
  // （bearer := 值/token := 值 不漏尾）。DeepSeek 意见亲核
  // 同病：分隔夹空格重复 bearer : : 值 分隔改
  // (?:\s*[:：=＝])+；引号内含空格值生产者整段剥、前端
  // 整行遮本就盖住。双端 [:：=＝] 分隔点各 4 处全改，
  // URL scheme/Win 盘符非凭据分隔不改（https::user@host
  // userinfo 含冒号本就遮）。
  BND + fw("bearer") + String.raw`(?:` + Q + String.raw`(?:` + SP
    + String.raw`*` + SEP + String.raw`)+` + SP + String.raw`*` + Q
    + String.raw`[^\s"',}\]]+|` + SP
    + String.raw`+(?:\\u002[27](?=(?:(?!\\u002[27])[^\r\n])*[A-Za-z0-9])|\\["'](?=(?:\\(?!["'])|[^"'\\])*[A-Za-z0-9])|["'` + "`"
    + String.raw`“‘](?=(?:\\.|[^"'` + "`"
    + String.raw`“”‘’\\])*[A-Za-z0-9])|(?=[^\s"',}\]]*[A-Za-z0-9])[^\s"',}\]]+)`
    // 加速学习35②: 无分隔引号/括号粘连 + 长含数字串粘连
    + `|${QSEG_GATED}|${BSEG_GATED}|${SSEG_GATED}|${DSEG_GATED}|${ESEG_GATED}|${CSEG_GATED}|${WSEG_LONG_GATED}`
    + String.raw`|(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+)`,
  // 裸Digest（加速学习34）：参数形/分隔/引号ASCII门/含数字串；
  // Digest 校验失败/digest 说明/message digest 计算照显。
  BND + fw("digest") + String.raw`(?:` + Q + String.raw`(?:` + SP
    + String.raw`*` + SEP + String.raw`)+` + SP + String.raw`*\S|` + SP
    + String.raw`+(?:(?:`
    + ["username", "realm", "nonce", "uri", "response", "algorithm",
       "qop", "nc", "cnonce", "opaque"].map(fw).join("|")
    + String.raw`)` + SP + String.raw`*[=＝]|\\u002[27](?=(?:(?!\\u002[27])[^\r\n])*[A-Za-z0-9])|\\?["'` + "`"
    + String.raw`“‘](?=[^\r\n]*[A-Za-z0-9])|(?=[A-Za-z0-9_\-]{8,}(?![A-Za-z0-9_\-]))(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]+)`
    // 加速学习35②同族: Digest"值"/Digest[值] 无分隔粘连
    + `|${QSEG_GATED}|${BSEG_GATED}|${SSEG_GATED}|${DSEG_GATED}|${ESEG_GATED}|${CSEG_GATED}|${WSEG_LONG_GATED})`,
  // 加速学习35①同族: JWT/bare key 前缀字母转义（精确大小写；
  // 本正则 i 旗使 sk-/eyJ 异case 亦遮属前端既有宽口径）
  String.raw`(?<![A-Za-z0-9_])(?:` + esc("sk")
    + String.raw`-[A-Za-z0-9_\-]{8,}|` + esc("gh") + `(?:[pousr]|`
    + ["p", "o", "u", "s", "r"].map((c) => uesc(c.charCodeAt(0))).join("|")
    + String.raw`)_[A-Za-z0-9_\-]{8,}|` + esc("github")
    + String.raw`(?:_|\\u005[fF])` + esc("pat")
    + String.raw`(?:_|\\u005[fF])[A-Za-z0-9_\-]{8,}|` + esc("eyJ")
    + String.raw`[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,})`,
  `${BND}${LOCATOR_KV_GUARD}${SECRET_KEY_I}(?:${SEGCH})?${Q}${SP}*(?:${SEP}${SP}*)+${Q}?(?:${fw("bearer")}${SP}+)?[^\\s"',}\\]]+`,
  // 加速学习35②同族: 凭据键无分隔引号粘连 token"值"
  `${BND}${LOCATOR_KV_GUARD}${SECRET_KEY_I}${QSEG_GATED}`,
  // 凭据键括号粘连 password（值）/token【值】（值门）
  `${BND}${NORMAL_KV_GUARD}${SECRET_KEY_I}(?:${BSEG_VALUE_GATED}|${SSEG_VALUE_GATED}|${DSEG_VALUE_GATED}|${ESEG_VALUE_GATED}|${CSEG_VALUE_GATED})`,
  // 36返工3H: 生成式值门键（signatures=enabled/
  // wwwAuthenticate=Bearer/signatures policy 照显，生产者同构；
  // proxy-authorization 空格裸门值同遮，www-authenticate 空格
  // 裸值照显既有口径不变）。
  // 38键前置段 prod_solr_url + 分隔任意后缀 token_extra
  // （元数据段排除，值门不变，生产者同构）
  `${BND}${NORMAL_KV_GUARD}(?:${GATED_KEY}`
    + `|${PREFIX_SEG}${GATED_KEY}(?:${ARB_CHAIN})?`
    + `|${GATED_KEY}${ARB_CHAIN})`
    + `(?:${SEGCH}(?:${TAIL_WORD}))*${GATED_SEG}`,
  `${BND}${NORMAL_KV_GUARD}(?:${GATED_KEY_WWWSEG})`
    + `(?:${SEGCH}(?:${TAIL_WORD}))*${GATED_SEG_NOSP}`,
  // 加速学习35: URL scheme 字母转义/全角斜杠、协议相对全角双斜杠
  String.raw`(?:[a-z\uff41-\uff5a\uff21-\uff3a]|` + LETTER_ESC
    + String.raw`)(?:[a-z0-9+.\-\uff41-\uff5a\uff21-\uff3a\uff10-\uff19]|`
    + LETTER_ESC + String.raw`)*(?:[:：]|\\u(?:003[aA]|ff1[aA]))`
    + SL + String.raw`{0,2}[^\s/@\\／＼]+@`,
  String.raw`(?:^|[^A-Za-z0-9_/\\／＼])` + SL
    + String.raw`{2,}[^\s/@"'?#\\／＼]+@`,
  REL_SECRET_PATH_PATTERN,
  String.raw`\b[0-9a-f]{32,}\b`,
  String.raw`[\u0000-\u001f\u007f]`,
].join("|"), "iu");
// 加速学习36①同族: 凭据键/头名无分隔长含数字串粘连
// （tokenabcXYZ123456，tokenCount=3 照显）。38返工: 自
// UNSANITIZED iu 正则拆出单独无 i 旗（fw 逐字母大小写不敏感
// 同口径），挂结构键正常值守卫防 tokenIds2Count=3/
// tokenIdsExtra2=primary 误遮，生产者 _STICK_LONG_RE 同构。
const STICK_LONG_RE = new RegExp(
  `${BND}${NORMAL_KV_GUARD}(?:${["token", "secret", "password", "passwd",
    "auth", "credential", "credentials", "session", "otp", "totp",
    "apikey", "jwt", "signature", "hmac", "passphrase",
    "authorization", "cookie", "digest", "sessionToken",
    "accessToken", "refreshToken", "idToken", "secretKey",
    "apiKey", "clientSecret", "privateKey", "authToken",
    "bearerToken", "csrfToken", "appSecret", "signingKey",
    "encryptionKey", "masterKey", "sessionId",
    "www-authenticate", "database-url",
    "connection-string"].map(fw).join("|")})`
    + String.raw`(?=[A-Za-z0-9_.\-]{8,}(?![A-Za-z0-9_.\-]))(?=[A-Za-z0-9_.\-]*\d)[A-Za-z0-9_.\-]+`,
  "u");
// 裸 Basic 本体须大小写敏感判 base64 形（防 Basic setup
// 正常句误伤），与生产者 _BASIC_BARE_RE 同形，单独无 i 旗。
const BASIC_BARE_RE = new RegExp(
  `${BND}${fw("basic")}(?:${Q}(?:${SP}*${SEP})+${SP}*${Q}|${SP}+${Q}`
  + `|${STICK_OPENER}|(?=[A-Za-z0-9+/]))`
  + String.raw`(?=[A-Za-z0-9+/]{8,}={0,2}(?![\w+/=]))`
  + String.raw`(?=[A-Za-z0-9+/]*[A-Z])(?=[A-Za-z0-9+/]*[a-z])`
  + String.raw`(?=[A-Za-z0-9+/]*(?:\d|(?:[A-Z][a-z]*){2}))`
  + String.raw`[A-Za-z0-9+/]+={0,2}`, "u");

// AKIA/ASIA 形 AWS key 大小写敏感（小写 akia 照显），与生产者
// _BARE_KEY_RE 同形，单独无 i 旗。
const AWS_KEY_RE = new RegExp(
  String.raw`(?<![A-Za-z0-9])(?:` + esc("AKIA") + `|` + esc("ASIA")
  + String.raw`)[A-Z0-9]{16}(?![A-Za-z0-9])`);
// URL 编码绕过：一至二层 %XX 解码后命中任一形态同遮蔽（与
// 生产者 _decoded_sensitive 同口径）；编码的正常 URL 解码后
// 不命中照显。无前缀裸密钥不做熵检测，明标残余。
const pctDecode = (s: string): string =>
  s.replace(/%([0-9a-f]{2})/gi,
    (_, h: string) => String.fromCharCode(parseInt(h, 16)));
const decodedSensitive = (r: string): boolean => {
  let cur = r;
  for (let i = 0; i < 2; i++) {
    const nxt = pctDecode(cur);
    if (nxt === cur) return false;
    cur = nxt;
    if (UNSANITIZED_REASON_RE.test(cur) || BASIC_BARE_RE.test(cur)
        || CAMEL_KV_RE.test(cur) || SCHEME_BARE_RE.test(cur)
        || GATED_CAMEL_RE.test(cur) || GATED_CAMEL2_RE.test(cur)
        || STICK_LONG_RE.test(cur)
        || AWS_KEY_RE.test(cur)) return true;
  }
  return false;
};

export function heartbeatReasonLabel(r: string): string {
  return UNSANITIZED_REASON_RE.test(r) || BASIC_BARE_RE.test(r)
    || CAMEL_KV_RE.test(r) || SCHEME_BARE_RE.test(r)
    || GATED_CAMEL_RE.test(r) || GATED_CAMEL2_RE.test(r)
    || STICK_LONG_RE.test(r)
    || AWS_KEY_RE.test(r)
    || (/%[0-9a-f]{2}/i.test(r) && decodedSensitive(r))
    ? "（含疑似未脱敏内容，前端不回显）"
    : clip(r, 200);
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function heartbeatSummaryView(d: any, nowMs: number = Date.now()): HeartbeatView {
  const bad = (detail: string): HeartbeatView => ({
    tone: "unknown", title: "心跳投影读不到（状态未知）", detail, lines: [],
  });
  if (!d || typeof d !== "object" || Array.isArray(d)
      || d.schema !== "snapshot-loop-public/v1"
      || !["ok", "degraded"].includes(d.state)
      || !Array.isArray(d.reasons)
      || d.reasons.some((r: unknown) => typeof r !== "string" || r.trim() === ""))
    return bad("心跳投影数据形状不对（schema/state/reasons 不合 snapshot-loop-public/v1），不能当心跳正常。");
  // 生产者不变量：reasons 非空 <=> state=degraded。对不上是形状坏，
  // 不挑一头报绿。
  if ((d.state === "degraded") !== (d.reasons.length > 0))
    return bad("心跳投影数据形状不对（state 与 reasons 对不上），不能当心跳正常。");
  const genMs = Date.parse(typeof d.generatedAt === "string" ? d.generatedAt : "");
  if (!Number.isFinite(genMs))
    return bad("心跳投影缺生成时间，没法判新鲜，不能当心跳正常。");
  const ageMs = nowMs - genMs;
  if (ageMs > HEARTBEAT_MAX_AGE_MS || ageMs < -60 * 1000)
    return bad(`心跳投影最后生成 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），已过期（最后 state=${d.state} 只是旧值），旧心跳不显示为现状，也不能当心跳正常。`);

  // 类型写错（非缺失/null）= 形状坏整卡 unknown；缺失/null =
  // 未知明标、tone 降 unknown，余下真字段照显。
  const failures = d.consecutiveFailures;
  if (failures !== undefined && failures !== null && !isCount(failures))
    return bad("心跳投影数据形状不对（consecutiveFailures 非非负整数），不能当心跳正常。");
  const stale = d.stale;
  if (stale !== undefined && stale !== null && typeof stale !== "boolean")
    return bad("心跳投影数据形状不对（stale 非布尔），不能当心跳正常。");
  const dc = d.degradedCounts;
  let dcTotal: number | null = null;
  let dcByType: Record<string, number> | null = null;
  if (dc !== undefined && dc !== null) {
    if (typeof dc !== "object" || Array.isArray(dc))
      return bad("心跳投影数据形状不对（degradedCounts 非对象），不能当心跳正常。");
    if (dc.total !== undefined && dc.total !== null) {
      if (!isCount(dc.total))
        return bad("心跳投影数据形状不对（degradedCounts.total 非非负整数），不能当心跳正常。");
      dcTotal = dc.total;
    }
    if (dc.byType !== undefined && dc.byType !== null) {
      if (typeof dc.byType !== "object" || Array.isArray(dc.byType)
          || Object.values(dc.byType).some((v) => !isCount(v))
          // 生产者已过滤路径/疑似 token 键；前端按同一受理
          // 条件再验，不合规是形状坏，不回显（React 转义之外
          // 多一层）。
          || Object.keys(dc.byType).some(isBadDegradedKey))
        return bad("心跳投影数据形状不对（degradedCounts.byType 非计数表），不能当心跳正常。");
      dcByType = dc.byType;
    }
    if (dcTotal !== null && dcByType !== null) {
      const sum = Object.values(dcByType).reduce((a, b) => a + b, 0);
      // 生产者：byType 只回显合规键，sum<=total；sum<total 必带
      // reason（state=degraded）。sum>total 或 ok 却对不上都是坏。
      if (sum > dcTotal || (sum !== dcTotal && d.state === "ok"))
        return bad("心跳投影数据形状不对（degradedCounts.byType 与 total 对不上），不能当心跳正常。");
    }
  }

  // 条件3：readFailedProviders 缺失/null=未知，[]=已知无失败，
  // 非空合法=单家读失败降级点名；形状坏（非数组/非字符串/
  // 名形不合/重复/>16/token 形）整卡 unknown 不回显。
  const rfp = d.readFailedProviders;
  let readFailed: string[] | null = null;
  if (rfp !== undefined && rfp !== null) {
    if (!Array.isArray(rfp) || rfp.length > 16
        || rfp.some(isBadProvider)
        || new Set(rfp).size !== rfp.length)
      return bad("心跳投影数据形状不对（readFailedProviders 非合法 provider 名单），不能当心跳正常。");
    readFailed = rfp;
  }
  const quotaNote = readFailed !== null && readFailed.length > 0
    ? `quota单家读失败：${readFailed.join("、")}` : null;

  const unknownParts: string[] = [];
  if (!isCount(failures)) unknownParts.push("连续失败次数");
  if (typeof stale !== "boolean") unknownParts.push("stale 标记");
  if (dcTotal === null) unknownParts.push("降级计数总数");
  if (dcByType === null) unknownParts.push("降级计数分类");
  if (readFailed === null) unknownParts.push("quota单家读失败名单");

  const lines: string[] = [
    `状态 state：${d.state}${d.state === "degraded" ? "（投影降级，见下方 reasons）" : ""}`,
    `生成时间：${d.generatedAt}（${heartbeatAgeLabel(ageMs)}）`,
    `stale：${stale === true ? "是（心跳已过期/上一轮未成功）" : stale === false ? "否" : "未知（字段缺失，不按正常算）"}`,
    `连续失败 consecutiveFailures：${isCount(failures) ? failures : "未知（字段缺失，不按 0 算）"}`,
  ];
  if (dcTotal === null) {
    lines.push("降级计数 degradedCounts：未知（字段缺失，不按 0 算）");
  } else if (dcByType === null) {
    lines.push(`降级计数 degradedCounts.total：${dcTotal}；byType 分类未知（字段缺失）`);
  } else {
    const entries = Object.entries(dcByType).sort((a, b) => b[1] - a[1]);
    const shown = entries.slice(0, 10)
      .map(([k, v]) => `${clip(k, 80)}=${v}`).join("、");
    const sum = entries.reduce((a, [, v]) => a + v, 0);
    lines.push(`降级计数 degradedCounts.total：${dcTotal}`
      + (entries.length ? `；byType：${shown}${entries.length > 10 ? `，另 ${entries.length - 10} 类未显示` : ""}` : "；byType：无分类")
      + (sum !== dcTotal ? `（byType 合计 ${sum} 与 total 不一致，含未回显键，只认 total）` : ""));
  }
  lines.push(readFailed === null
    ? "quota单家读失败：未知（字段缺失，不按无失败算）"
    : quotaNote ?? "quota单家读失败：无");
  if (d.reasons.length > 0) {
    for (const r of d.reasons.slice(0, 20)) lines.push(`reasons：${heartbeatReasonLabel(r)}`);
    if (d.reasons.length > 20) lines.push(`reasons 另 ${d.reasons.length - 20} 条未显示`);
  } else {
    lines.push("reasons：无");
  }

  const alert = stale === true || (isCount(failures) && failures > 0);
  if (alert)
    return {
      tone: "alert",
      title: `心跳投影报警：${stale === true ? "stale（心跳过期）" : ""}${stale === true && isCount(failures) && failures > 0 ? " · " : ""}${isCount(failures) && failures > 0 ? `连续失败 ${failures} 次` : ""}${quotaNote ? ` · ${quotaNote}` : ""}`,
      detail: `数据时间 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），state=${d.state}。${quotaNote ? `${quotaNote}。` : ""}本地接读，空间未部署前你入口还看不到这张卡。`,
      lines,
    };
  // quota 单家读失败非空即使 state 被绕过写成 ok 也不假绿：
  // tone 降 unknown，title/detail 折叠外点名（banner 无需改）。
  if (d.state === "degraded" || unknownParts.length > 0 || quotaNote)
    return {
      tone: "unknown",
      title: d.state === "degraded"
        ? `心跳投影降级（${quotaNote ? `${quotaNote}，` : ""}状态未知，不等于正常）`
        : quotaNote && unknownParts.length === 0
          ? `心跳投影降级（${quotaNote}，不按正常算）`
          : `心跳投影部分未知：${[...unknownParts, ...(quotaNote ? [quotaNote] : [])].join("、")}（不按 0/正常算）`,
      detail: `数据时间 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），state=${d.state}。${quotaNote ? `${quotaNote}。` : ""}本地接读，空间未部署前你入口还看不到这张卡。`,
      lines,
    };
  return {
    tone: "ok",
    title: "心跳投影正常",
    detail: `数据时间 ${d.generatedAt}（${heartbeatAgeLabel(ageMs)}），state=ok，stale=否，连续失败 0。本地接读，空间未部署前你入口还看不到这张卡。`,
    lines,
  };
}
