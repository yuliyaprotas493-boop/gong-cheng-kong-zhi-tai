/** 把后端文字收成给人看的短句：去掉虚拟机路径、产物路径、字节数和原始日志痕迹。 */
export function plainLine(input: string): string {
  let text = input.replace(/\s+/g, " ").trim();
  text = text.replace(/\/workspace\/\S+/g, "");
  text = text.replace(/\bwork\/g-[A-Za-z0-9]+\/\S+/g, "");
  text = text.replace(/\bproject\/\s*/g, "");
  text = text.replace(/\bcwd=\S+/g, "");
  text = text.replace(/\brc=\d+/g, "");
  text = text.replace(/\d+\s*字节/g, "");
  text = text.replace(/\s{2,}/g, " ").replace(/^[·\s]+|[·\s]+$/g, "").trim();
  return text;
}
