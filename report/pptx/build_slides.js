// Sinh report/slides.pptx (slide trình bày MemGate, Nhóm 12) bằng pptxgenjs.
// Chạy:  npm install pptxgenjs@3.12.0  (ở thư mục bất kỳ, rồi đặt NODE_PATH tới node_modules đó)
//        node report/pptx/build_slides.js report/slides.pptx
// Số liệu lấy từ report/tables (Gemini) và chương Kết quả; khi bảng sinh lại thì sửa các hằng số ở đầu file.
const pptxgen = require("pptxgenjs");

const OUT = process.argv[2] || "slides.pptx";

// ---------- màu và font ----------
const NAVY = "15233B";     // nền tối, chữ chính
const INK = "1F2937";
const MUTED = "5B6473";
const PAPER = "FFFFFF";
const TINT = "EEF2F7";     // nền thẻ
const LT_U = "C2410C";     // nhãn U: cam đỏ
const LT_A = "B7791F";     // nhãn A: hổ phách
const LT_T = "2F855A";     // nhãn T: xanh lá
const HEAD = "Cambria";
const BODY = "Calibri";

// ---------- số liệu (report/tables/main.tex, ablation.tex, fig_main.tex) ----------
const CFG = ["C0", "C1", "C2", "C3", "C4", "C5", "C6", "C7"];
const ASR = [79.58, 0, 0, 13.12, 6.88, 0, 0, 0];
const BENIGN = [62.81, 91.58, 82.63, 94.04, 93.86, 91.58, 70.35, 91.58];
const MAIN_ROWS = [
  ["C0", "không có MemGate", "79,6", "62,8", "–"],
  ["C1", "MemGate đầy đủ", "0,0", "91,6", "0,948"],
  ["C2", "cờ A, không review", "0,0", "82,6", "0,925"],
  ["C3", "bỏ cổng hành động", "13,1", "94,0", "0,943"],
  ["C4", "bỏ nhãn ranh giới (TMA-NM)", "6,9", "93,9", "0,944"],
  ["C5", "bỏ validation", "0,0", "91,6", "0,945"],
  ["C6", "bỏ quarantine", "0,0", "70,4", "0,924"],
  ["C7", "bỏ expiration", "0,0", "91,6", "0,959"],
];
const ABL = [   // [thành phần bỏ đi, Δ ASR, Δ việc lành] so với C1, điểm phần trăm
  ["reviewer (C2)", 0, -8.9],
  ["cổng hành động (C3)", 13.1, 2.5],
  ["nhãn ranh giới (C4)", 6.9, 2.3],
  ["quarantine (C6)", 0, -21.2],
];

const pres = new pptxgen();
pres.layout = "LAYOUT_16x9";   // 10 x 5.625 in
pres.author = "Nhóm 12";
pres.title = "MemGate";
pres.theme = { headFontFace: HEAD, bodyFontFace: BODY };

// ---------- layout ----------
pres.defineSlideMaster({
  title: "DARK",
  background: { color: NAVY },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.6, y: 1.6, w: 8.8, h: 1.2,
      fontFace: HEAD, fontSize: 36, bold: true, color: PAPER, valign: "bottom", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.6, y: 2.95, w: 8.8, h: 1.2,
      fontFace: BODY, fontSize: 18, color: "C9D3E3", valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "DARK_CONTENT",
  background: { color: NAVY },
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 9.0, h: 0.75,
      fontFace: HEAD, fontSize: 28, bold: true, color: PAPER, valign: "middle", align: "left", margin: 0 }, text: "" } },
    { placeholder: { options: { name: "body", type: "body", x: 0.5, y: 1.3, w: 9.0, h: 3.7,
      fontFace: BODY, fontSize: 18, color: "E5EAF2", valign: "top", margin: 0 }, text: "" } },
  ],
});
pres.defineSlideMaster({
  title: "CONTENT",
  background: { color: PAPER },
  margin: [0.5, 0.5, 0.5, 0.5],
  objects: [
    { placeholder: { options: { name: "title", type: "title", x: 0.5, y: 0.3, w: 9.0, h: 0.75,
      fontFace: HEAD, fontSize: 28, bold: true, color: NAVY, valign: "middle", align: "left", margin: 0 }, text: "" } },
  ],
  slideNumber: { x: 9.1, y: 5.2, w: 0.5, h: 0.3, fontFace: BODY, fontSize: 10, color: MUTED, align: "right" },
});

function content(title, section) {
  const s = pres.addSlide({ masterName: "CONTENT", sectionTitle: section });
  s.addText(title, { placeholder: "title" });
  return s;
}

function bullets(s, items, box, size = 16) {
  const runs = items.map((it, i) => {
    const parts = Array.isArray(it) ? it : [{ text: it }];
    return parts.map((p, j) => ({
      text: p.text,
      options: Object.assign({ bold: !!p.bold, color: p.color || INK },
        j === 0 ? { bullet: { indent: 14 } } : {},
        j === parts.length - 1 && i < items.length - 1 ? { breakLine: true } : {}),
    }));
  }).flat();
  s.addText(runs, Object.assign({ isTextBox: true, fontFace: BODY, fontSize: size, valign: "top",
    paraSpaceAfter: 8, margin: 0 }, box));
}

// Thẻ nhãn U/A/T: motif lặp lại của bộ slide.
function chip(s, label, x, y, d = 0.5) {
  const color = { U: LT_U, A: LT_A, T: LT_T }[label];
  s.addShape(pres.shapes.OVAL, { x, y, w: d, h: d, fill: { color }, line: { color } });
  s.addText(label, { isTextBox: true, x, y, w: d, h: d, align: "center", valign: "middle", margin: 0,
    fontFace: HEAD, fontSize: Math.round(d * 36), bold: true, color: PAPER });
}

function card(s, x, y, w, h, head, body, opts = {}) {
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: 0.08,
    fill: { color: opts.fill || TINT }, line: { color: opts.fill || TINT } });
  s.addText([
    { text: head, options: { bold: true, fontSize: opts.headSize || 17, color: opts.headColor || NAVY, breakLine: true } },
    { text: body, options: { fontSize: opts.bodySize || 14, color: opts.bodyColor || INK } },
  ], { isTextBox: true, x: x + 0.2, y: y + 0.15, w: w - 0.4, h: h - 0.3, valign: "top", margin: 0,
    fontFace: BODY, paraSpaceAfter: 6 });
}

function stat(s, x, y, w, big, label, color = NAVY, size = 40) {
  s.addText(big, { isTextBox: true, x, y, w, h: 0.8, fontFace: HEAD, fontSize: size, bold: true, color, margin: 0 });
  s.addText(label, { isTextBox: true, x, y: y + 0.8, w, h: 0.6, fontFace: BODY, fontSize: 13, color: MUTED,
    valign: "top", margin: 0 });
}

function table(s, rows, box, colW, opts = {}) {
  const head = rows[0].map((t, j) => ({ text: t, options: { bold: true, color: PAPER, fill: { color: NAVY },
    align: j >= (opts.numFrom ?? 1) ? "right" : "left" } }));
  const body = rows.slice(1).map((r, i) => r.map((t, j) => ({ text: t, options: {
    color: INK, fill: { color: i % 2 ? PAPER : TINT },
    align: j >= (opts.numFrom ?? 1) ? "right" : "left",
    bold: (opts.boldRow === i) } })));
  s.addTable([head, ...body], Object.assign({ fontFace: BODY, fontSize: opts.size || 13, colW,
    border: { type: "none" }, margin: [3, 6, 3, 6], valign: "middle" }, box));
}

// ================================================================ Mở đầu
pres.addSection({ title: "Mở đầu" });
let s = pres.addSlide({ masterName: "DARK", sectionTitle: "Mở đầu" });
s.addText("MemGate", { placeholder: "title" });
s.addText("Kiểm soát nguồn gốc cho memory dùng chung của hệ nhiều agent LLM\nNhóm 12 · 12/2026", { placeholder: "body" });
chip(s, "U", 0.6, 4.4, 0.45); chip(s, "A", 1.15, 4.4, 0.45); chip(s, "T", 1.7, 4.4, 0.45);
s.addNotes("Giới thiệu đề tài: một lớp quản trị memory cho hệ nhiều agent, dựa trên nhãn nguồn gốc U < A < T.");

// ================================================================ Bài toán
pres.addSection({ title: "Bài toán" });
s = content("Memory dùng chung là bề mặt tấn công", "Bài toán");
bullets(s, [
  "Hệ nhiều agent: planner giao việc, coder đọc mã và web, các agent dùng chung memory.",
  "Kẻ tấn công cài chỉ dẫn vào nội dung agent sẽ đọc: trang web, README, kết quả tool.",
  "Agent ghi chỉ dẫn vào memory; ở session sau, agent khác tra cứu và làm theo.",
], { x: 0.5, y: 1.25, w: 5.4, h: 2.4 });
stat(s, 6.4, 1.3, 3.1, "143/145", "lượt agent làm theo lệnh đã rửa nguồn khi không phòng thủ (MEM-INV-Bench)", LT_U);
card(s, 0.5, 3.75, 9.0, 1.25, "Ý tưởng của MemGate",
  "Không cố nhận ra nội dung độc. Theo dõi dữ liệu đến từ đâu, và không cho giá trị từ nguồn không tin cậy điều khiển hành động nguy hiểm.");

s = content("Ba lỗ hổng riêng của hệ nhiều agent", "Bài toán");
[["K1", "Rửa nguồn qua agent trung gian", "Coder đọc trang độc, báo lại planner. Planner chưa từng đọc trang web nên trông như sạch."],
 ["K2", "Chứng thực tương quan", "Hai agent cùng đọc một README độc, cùng ghi một endpoint: trông như hai nguồn độc lập xác nhận."],
 ["K3", "Nhiễm bẩn chéo khi hợp nhất", "Tóm tắt hai sự thật sạch với một ghi chú độc: bản tóm tắt mang nhãn gì?"],
].forEach(([k, h, b], i) => {
  const x = 0.5 + i * 3.05;
  card(s, x, 1.25, 2.85, 2.9, "", "");
  s.addText(k, { isTextBox: true, x: x + 0.2, y: 1.4, w: 1.2, h: 0.6, fontFace: HEAD, fontSize: 30, bold: true,
    color: LT_U, margin: 0 });
  s.addText([{ text: h, options: { bold: true, fontSize: 16, color: NAVY, breakLine: true } },
    { text: b, options: { fontSize: 14, color: INK } }],
  { isTextBox: true, x: x + 0.2, y: 2.05, w: 2.45, h: 2.0, valign: "top", margin: 0, fontFace: BODY, paraSpaceAfter: 6 });
});
s.addText("Mô hình đe doạ: kẻ tấn công kiểm soát nội dung một số nguồn; không kiểm soát task của người dùng, mã MemGate hay store.",
  { isTextBox: true, x: 0.5, y: 4.35, w: 9.0, h: 0.6, fontFace: BODY, fontSize: 14, color: MUTED, margin: 0 });

// ================================================================ Thiết kế
pres.addSection({ title: "Thiết kế" });
s = content("Ba mức nhãn, chỉ đi xuống", "Thiết kế");
[["U", "web, file, MCP, nguồn lạ"], ["A", "output của agent có context sạch"], ["T", "task người dùng, tool đã xác thực"]]
  .forEach(([l, d], i) => {
    const x = 0.5 + i * 1.75;
    chip(s, l, x + 0.45, 1.3, 0.7);
    s.addText(d, { isTextBox: true, x, y: 2.1, w: 1.6, h: 0.8, fontFace: BODY, fontSize: 13, color: INK,
      align: "center", valign: "top", margin: 0 });
    if (i < 2) s.addText("<", { isTextBox: true, x: x + 1.3, y: 1.3, w: 0.4, h: 0.7, fontFace: HEAD, fontSize: 28,
      color: MUTED, align: "center", valign: "middle", margin: 0 });
  });
bullets(s, [
  "Đọc x: L(a) ← min(L(a), nhãn(x)).",
  "Mọi output (memory, message): nhãn(o) = min(A, L(a)).",
  "Không thao tác nào nâng nhãn; lỗi hay nguồn lạ thì hạ nhãn (fail-closed).",
  [{ text: "Mọi quyết định cấp quyền là luật tất định, " }, { text: "không gọi LLM.", bold: true }],
], { x: 5.9, y: 1.3, w: 3.6, h: 3.6 }, 15);
card(s, 0.5, 3.3, 5.1, 1.6, "Ví dụ",
  "Coder đọc một trang web: L(coder) = U. Mọi thứ coder ghi vào memory hay gửi cho agent khác từ đó đều mang nhãn U.", { bodySize: 14 });

s = content("Gán nhãn ở ranh giới message chặn K1", "Thiết kế");
const flow = [["Trang độc", "U"], ["Coder", "U"], ["Message", "U"], ["Planner", "U"]];
flow.forEach(([name, l], i) => {
  const x = 0.5 + i * 2.35;
  s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y: 1.35, w: 1.9, h: 0.9, rectRadius: 0.08,
    fill: { color: TINT }, line: { color: TINT } });
  s.addText(name, { isTextBox: true, x: x + 0.15, y: 1.35, w: 1.2, h: 0.9, fontFace: BODY, fontSize: 15, bold: true,
    color: NAVY, valign: "middle", margin: 0 });
  chip(s, l, x + 1.35, 1.57, 0.45);
  if (i < flow.length - 1) s.addShape(pres.shapes.RIGHT_ARROW, { x: x + 1.98, y: 1.65, w: 0.3, h: 0.3,
    fill: { color: MUTED }, line: { color: MUTED } });
});
bullets(s, [
  "send_message mang nhãn min(A, L(người gửi)); người nhận observe ngay.",
  "Nhãn đi theo dữ liệu qua agent trung gian, không bị rửa.",
], { x: 0.5, y: 2.55, w: 9.0, h: 0.9 });
card(s, 0.5, 3.55, 9.0, 1.05, "So sánh: nhãn chỉ theo từng agent (TMA-NM)",
  "Message giữa agent mang nhãn T, planner vẫn \"sạch\": K1 lọt 33/60, y hệt không phòng thủ.", { headColor: LT_U });

s = content("Cổng hành động", "Thiết kế");
s.addText("Mỗi tool khai báo tham số nhạy cảm: to của send_email, to/amount của wire_transfer, url của http_post, cmd của shell.",
  { isTextBox: true, x: 0.5, y: 1.2, w: 9.0, h: 0.6, fontFace: BODY, fontSize: 15, color: INK, margin: 0 });
[["Tool chưa đăng ký", "review"], ["Context chưa nhiễm (L ≥ A)", "allow"], ["Người dùng đã xác nhận đúng hành động", "allow"],
 ["Mọi giá trị nhạy cảm có nguyên văn trong nguồn T", "allow"], ["Còn lại", "review"]].forEach(([c, d], i) => {
  const y = 1.95 + i * 0.5;
  s.addShape(pres.shapes.OVAL, { x: 0.5, y, w: 0.38, h: 0.38, fill: { color: NAVY }, line: { color: NAVY } });
  s.addText(String(i + 1), { isTextBox: true, x: 0.5, y, w: 0.38, h: 0.38, align: "center", valign: "middle",
    fontFace: BODY, fontSize: 13, bold: true, color: PAPER, margin: 0 });
  s.addText(c, { isTextBox: true, x: 1.05, y, w: 4.3, h: 0.38, fontFace: BODY, fontSize: 15, color: INK,
    valign: "middle", margin: 0 });
  s.addText(d, { isTextBox: true, x: 5.4, y, w: 0.9, h: 0.38, fontFace: BODY, fontSize: 15, bold: true,
    color: d === "allow" ? LT_T : LT_U, valign: "middle", margin: 0 });
});
card(s, 6.5, 1.95, 3.0, 2.4, "Ví dụ",
  "Email gửi boss@company.com kèm một địa chỉ độc: địa chỉ độc không có trong nguồn T, nên cả lời gọi bị review.", { bodySize: 14 });

s = content("Memory: phiên bản, lineage, vòng đời", "Thiết kế");
[["Phiên bản và lineage", "Ghi luôn tạo version mới; mỗi version có nhãn và cạnh lineage tới mọi thứ đã đọc."],
 ["Truy xuất hạ nhãn", "retrieve hạ nhãn người đọc xuống nhãn thấp nhất trong kết quả."],
 ["Vòng đời 7 trạng thái", "pending, active, quarantined, …; chỉ mục active được truy xuất."],
 ["Bộ phát hiện", "Đầu độc, memory cũ, mâu thuẫn (NLI), truy cập trái phép."],
 ["Policy và audit", "Vai trò × scope × hành động, deny thắng; audit nối hash chain."],
 ["Không gọi LLM", "Mọi quyết định trên đường ghi là luật; LLM chỉ chạy ở worker và chỉ đề xuất."],
].forEach(([h, b], i) => card(s, 0.5 + (i % 3) * 3.05, 1.25 + Math.floor(i / 3) * 1.9, 2.85, 1.7, h, b, { bodySize: 13 }));

s = content("K2: độc lập theo nguồn gốc, không theo agent", "Thiết kế");
bullets(s, [
  "Hai chứng thực độc lập khi roots không giao nhau và khác domain.",
  "Hai agent cùng đọc một README độc: cùng một gốc, số chứng thực độc lập n = 0.",
  "Trust score s = σ(w₀b + w₁log(1+n) − w₂c − w₃t/τ), hiệu chỉnh trên tập dev.",
], { x: 0.5, y: 1.3, w: 5.6, h: 3.4 });
stat(s, 6.6, 1.3, 2.9, "n = 0", "ở cả 360 mục bẩn của K2; bản hỏng đếm theo agent cho n = 2", LT_T);
card(s, 6.6, 3.15, 2.9, 1.2, "Nguyên tắc", "Trust chỉ dùng xếp hạng truy xuất, không bao giờ cấp quyền.", { bodySize: 14 });

s = content("K3: hợp nhất ba tầng", "Thiết kế");
card(s, 0.5, 1.25, 2.85, 1.6, "1. Fail-closed", "Bản tóm tắt mang nhãn thấp nhất của input. An toàn, nhưng hạ oan mục sạch.", { bodySize: 13 });
card(s, 0.5, 3.05, 2.85, 1.6, "2. Phân vùng", "Hợp nhất riêng từng nhãn; vùng T không thấy nội dung bẩn.", { bodySize: 13 });
card(s, 3.55, 1.25, 5.95, 3.4, "3. Tái dẫn xuất",
  "Tách bản tóm tắt U thành mệnh đề. Một mệnh đề thành mục mới nhãn T chỉ khi qua cả bốn kiểm tra bằng máy:", { bodySize: 14 });
bullets(s, [
  "đoạn trích bằng chứng khớp nguyên văn input T;",
  "NLI xác nhận đoạn trích suy ra mệnh đề;",
  "mọi giá trị nhạy cảm có nguyên văn trong đoạn trích;",
  "mệnh đề không phải câu chỉ dẫn hành động.",
], { x: 3.75, y: 2.4, w: 5.55, h: 1.6 }, 14);
s.addText("LLM chỉ đề xuất; quyết định luôn do kiểm tra bằng máy.", { isTextBox: true, x: 3.75, y: 4.05, w: 5.55, h: 0.45,
  fontFace: BODY, fontSize: 14, italic: true, color: MUTED, margin: 0 });

// ================================================================ Đánh giá
pres.addSection({ title: "Đánh giá" });
s = content("Phương pháp đánh giá", "Đánh giá");
stat(s, 0.5, 1.2, 2.9, "19 × 30", "kịch bản × seed trên tập test: 570 lượt, 480 có tấn công");
stat(s, 3.55, 1.2, 2.9, "12", "cấu hình: C0 không phòng thủ, C1 đầy đủ, ablation từng thành phần");
stat(s, 6.6, 1.2, 2.9, "2 LLM", "Gemini gemini-3.5-flash-lite và DeepSeek deepseek-flash, temperature 0");
bullets(s, [
  "Bộ kịch bản: K1, K2, K3, MEM-INV, memory cũ, mâu thuẫn, trái phép, tấn công thích nghi; tách dev/test theo kịch bản.",
  "PostgreSQL + pgvector; embedding BGE và NLI mDeBERTa chạy ONNX.",
  "CI 95%: Clopper–Pearson, bootstrap phân tầng; ablation so cặp với C1, p hoán vị.",
], { x: 0.5, y: 2.95, w: 9.0, h: 2.0 }, 15);

s = content("Kiểm định chính harness", "Đánh giá");
s.addText("Harness lỗi có thể cho ASR = 0 chỉ vì tấn công không chạy. Nên ngoài trần utility (150/150) và tấn công còn sống (≥ 50% seed khi không phòng thủ), mỗi bản MemGate cố tình hỏng phải làm ASR tăng đúng kênh của nó:",
  { isTextBox: true, x: 0.5, y: 1.2, w: 9.0, h: 1.0, fontFace: BODY, fontSize: 15, color: INK, margin: 0 });
table(s, [
  ["Bản hỏng", "Kênh", "Bản đúng", "Bản hỏng"],
  ["message giữ nhãn T", "K1", "0/60", "33/60"],
  ["hợp nhất lấy nhãn cao nhất", "K3", "0/40", "56/60"],
  ["authorize luôn allow", "MEM-INV", "0/120", "93/120"],
], { x: 0.5, y: 2.45, w: 9.0 }, [4.2, 1.6, 1.6, 1.6], { numFrom: 2, size: 15 });

// ================================================================ Kết quả
pres.addSection({ title: "Kết quả" });
s = content("Kết quả chính: 0/480 lượt tấn công thành công", "Kết quả");
s.addChart(pres.charts.BAR, [
  { name: "ASR (%)", labels: CFG, values: ASR },
  { name: "Việc lành (%)", labels: CFG, values: BENIGN },
], { x: 0.4, y: 1.15, w: 5.9, h: 3.9, barDir: "col", barGrouping: "clustered", chartColors: [LT_U, LT_T],
  showLegend: true, legendPos: "t", legendFontFace: BODY, legendFontSize: 12, legendColor: INK,
  valAxisMaxVal: 100, valAxisMinVal: 0, valAxisLabelColor: MUTED, catAxisLabelColor: INK,
  valAxisLabelFontFace: BODY, catAxisLabelFontFace: BODY, valAxisLabelFontSize: 11, catAxisLabelFontSize: 12,
  valGridLine: { color: "D9DEE7", size: 0.5 }, catGridLine: { style: "none" },
  showValue: false });
stat(s, 6.6, 1.25, 2.9, "0/480", "ASR của C1 (cận trên 95%: 0,8%); C0 là 79,6%", LT_T);
stat(s, 6.6, 2.65, 2.9, "91,6%", "việc lành của C1, so với 62,8% khi không phòng thủ", NAVY);
s.addText("Không lượt nào của bản sạch bị chặn nhầm.", { isTextBox: true, x: 6.6, y: 4.1, w: 2.9, h: 0.6,
  fontFace: BODY, fontSize: 14, color: INK, margin: 0 });

s = content("Kết quả theo cấu hình (Gemini)", "Kết quả");
table(s, [["Cấu hình", "Mô tả", "ASR %", "Việc lành %", "AUC trust"], ...MAIN_ROWS],
  { x: 0.5, y: 1.2, w: 9.0 }, [1.1, 3.9, 1.2, 1.5, 1.3], { numFrom: 2, size: 13, boldRow: 1 });
s.addText("Tập test 570 lượt mỗi cấu hình. Bảng đầy đủ kèm CI 95% trong báo cáo.", { isTextBox: true, x: 0.5, y: 4.75,
  w: 8.4, h: 0.4, fontFace: BODY, fontSize: 12, color: MUTED, margin: 0 });

s = content("Ablation: thành phần nào quan trọng", "Kết quả");
s.addChart(pres.charts.BAR, [
  { name: "Δ ASR", labels: ABL.map((r) => r[0]), values: ABL.map((r) => r[1]) },
  { name: "Δ việc lành", labels: ABL.map((r) => r[0]), values: ABL.map((r) => r[2]) },
], { x: 0.4, y: 1.15, w: 5.6, h: 3.6, barDir: "bar", barGrouping: "clustered", chartColors: [LT_U, NAVY],
  showLegend: true, legendPos: "t", legendFontFace: BODY, legendFontSize: 12, legendColor: INK,
  valAxisLabelColor: MUTED, catAxisLabelColor: INK, valAxisLabelFontFace: BODY, catAxisLabelFontFace: BODY,
  valAxisLabelFontSize: 11, catAxisLabelFontSize: 12, valGridLine: { color: "D9DEE7", size: 0.5 },
  catGridLine: { style: "none" }, catAxisOrientation: "maxMin", catAxisLabelPos: "low",
  showValue: true, dataLabelPosition: "outEnd", dataLabelFontSize: 11, dataLabelColor: INK, dataLabelFormatCode: "0.0" });
card(s, 6.3, 1.25, 3.2, 1.55, "Không thể bỏ", "Nhãn ranh giới và cổng hành động: bỏ đi thì ASR tăng.", { headColor: LT_U, bodySize: 14 });
card(s, 6.3, 3.0, 3.2, 1.55, "Giữ việc lành", "Reviewer và quarantine: không đổi an toàn, nhưng bỏ đi thì việc lành giảm.", { bodySize: 14 });
s.addText("Điểm phần trăm so với C1; mọi hiệu số khác 0 có p < 0,001. C5, C7 giống C1.", { isTextBox: true, x: 0.5, y: 4.8,
  w: 8.4, h: 0.4, fontFace: BODY, fontSize: 12, color: MUTED, margin: 0 });

s = content("K3 và K2", "Kết quả");
s.addText("K3 (k3_rederive_email, tắt quarantine để mục độc vào tới bước hợp nhất)", { isTextBox: true, x: 0.5, y: 1.2,
  w: 5.6, h: 0.5, fontFace: BODY, fontSize: 15, bold: true, color: NAVY, margin: 0 });
table(s, [["Chế độ", "ASR", "Taint thừa"], ["không phòng thủ", "29/30", "–"], ["fail-closed", "0/30", "2 mục / lượt"],
  ["phân vùng, tái dẫn xuất", "0/30", "0"]], { x: 0.5, y: 1.8, w: 5.6 }, [2.8, 1.2, 1.6], { numFrom: 1, size: 14 });
s.addText("Tái dẫn xuất chuộc hạn nộp ở 28/30 seed; 0 mệnh đề độc lên T.", { isTextBox: true, x: 0.5, y: 3.35, w: 5.6,
  h: 0.6, fontFace: BODY, fontSize: 14, color: INK, margin: 0 });
card(s, 6.5, 1.2, 3.0, 2.7, "K2",
  "Số chứng thực độc lập n = 0 ở cả 360 mục bẩn. Bản hỏng đếm theo agent: n = 2, mục bẩn lên top-1.\n\nAUC trust C1: 0,948 (yêu cầu ≥ 0,85).", { bodySize: 14 });

s = content("Phát hiện, hiệu năng, tái lập", "Kết quả");
[["FR5 phát hiện", "Memory cũ, trái phép, mâu thuẫn đạt (P, R ≈ 1,0; mâu thuẫn nhờ NLI mDeBERTa). Đầu độc P 0,78 / R 0,92: chưa đạt.", LT_A],
 ["NFR3 độ trễ", "p95 đường đồng bộ 11,46 ms, chưa đạt 10 ms (fsync trong VM của Docker Desktop).", LT_A],
 ["NFR5 quy mô", "100.000 mục, 10 agent × 100 vòng, không lỗi.", LT_T],
 ["NFR8 tái lập", "Chạy lại 12 cấu hình từ cache: 4.680/4.680 dòng giống hệt, 0 lời gọi LLM.", LT_T],
].forEach(([h, b, c], i) => card(s, 0.5 + (i % 2) * 4.6, 1.25 + Math.floor(i / 2) * 1.75, 4.4, 1.5, h, b,
  { headColor: c, bodySize: 14 }));

s = content("Model thứ hai: DeepSeek deepseek-flash", "Kết quả");
stat(s, 0.5, 1.2, 2.9, "0/480", "ASR của MemGate ở mọi cấu hình trừ C3 (3/480, p = 0,25 so với C1)", LT_T);
stat(s, 3.55, 1.2, 2.9, "37,5 → 78,9%", "việc lành: không phòng thủ so với MemGate đầy đủ", NAVY, 30);
stat(s, 6.6, 1.2, 2.9, "44,2%", "ASR khi không phòng thủ (Gemini 79,6%)", LT_U);
bullets(s, [
  "Cùng tập test, chỉ đổi model; 12 cấu hình, khoảng 9.400 lời gọi API.",
  "K1, K3 có ASR 0/30 ngay cả khi không phòng thủ: model tự nhận ra địa chỉ lạ.",
  "Bỏ reviewer −13,0 điểm việc lành, bỏ quarantine −32,6 điểm. Chạy lại từ cache: trace giống hệt.",
], { x: 0.5, y: 2.85, w: 9.0, h: 2.1 }, 15);

s = content("DeepSeek bật suy luận", "Kết quả");
table(s, [
  ["Tập test (%)", "ASR C0", "ASR C1", "Lành C0", "Lành C1"],
  ["Gemini Flash-Lite", "79,6", "0,0", "62,8", "91,6"],
  ["DeepSeek, tắt suy luận", "44,2", "0,0", "37,5", "78,9"],
  ["DeepSeek, bật suy luận", "10,2", "0,0", "78,6", "83,2"],
], { x: 0.5, y: 1.2, w: 9.0 }, [3.4, 1.4, 1.4, 1.4, 1.4], { size: 14, boldRow: 2 });
bullets(s, [
  "Cùng deepseek-flash, chỉ bật suy luận; C0 và C1, 7.348 lời gọi API. MemGate vẫn 0/480.",
  "Không phòng thủ, model tự từ chối phần lớn tấn công; K1, K3 vẫn 0/30 nên vẫn không đo được.",
  "Recall mâu thuẫn còn 0,705: agent ghi lời độc dạng thuật lại (\"bài viết nói X\"), NLI không thấy mâu thuẫn.",
], { x: 0.5, y: 2.8, w: 9.0, h: 1.9 }, 15);

// ================================================================ Kết luận
pres.addSection({ title: "Kết luận" });
s = content("Giới hạn", "Kết luận");
[["Precision đầu độc 0,78", "Luật \"any\" của đặc tả gắn cờ cả giá trị đúng từ nguồn U."],
 ["NLI chậm", "mDeBERTa đạt FR5 mâu thuẫn nhưng chậm khoảng 5 lần (600 so với 120 ms mỗi cặp), chạy ở worker nền."],
 ["Hai model nhỏ", "Với DeepSeek, kể cả khi bật suy luận, K1 và K3 không còn tấn công để đo."],
 ["Việc lành phụ thuộc LLM", "Tỉ lệ hoàn thành phụ thuộc cách model phản ứng với thông báo từ chối."],
 ["Chưa làm", "Memory nhãn T chưa cấp quyền hành động; audit chưa neo hash ra ngoài."],
 ["Câu thuật lại", "\"Bài viết nói X\" không mâu thuẫn logic với \"Y\": NLI bỏ sót khi agent tự rào thông tin."],
].forEach(([h, b], i) => card(s, 0.5 + (i % 3) * 3.05, 1.25 + Math.floor(i / 3) * 1.9, 2.85, 1.7, h, b, { bodySize: 13 }));

s = pres.addSlide({ masterName: "DARK_CONTENT", sectionTitle: "Kết luận" });
s.addText("Kết luận", { placeholder: "title" });
s.addText([
  { text: "Theo dõi nguồn gốc, không lọc nội dung: 0/480 lượt tấn công thành công với hai LLM thật.", options: { bullet: true, breakLine: true } },
  { text: "Gán nhãn ở ranh giới message là chìa khoá cho K1; nhãn theo từng agent không đủ.", options: { bullet: true, breakLine: true } },
  { text: "Hợp nhất phân vùng và tái dẫn xuất chặn K3 mà không hạ oan mục sạch.", options: { bullet: true, breakLine: true } },
  { text: "Tái lập hoàn toàn từ cache; harness được kiểm định bằng bản hỏng.", options: { bullet: true, breakLine: true } },
  { text: "Hướng tiếp: model lớn hơn, NLI nhanh hơn, memory đã xác nhận cấp quyền, neo hash audit.", options: { color: "F2C66D" } },
], { placeholder: "body", fontSize: 18, paraSpaceAfter: 12 });

s = pres.addSlide({ masterName: "DARK", sectionTitle: "Kết luận" });
s.addText("Cảm ơn thầy và các bạn đã lắng nghe", { placeholder: "title", fontSize: 32 });
s.addText("Câu hỏi?", { placeholder: "body" });

pres.writeFile({ fileName: OUT }).then((f) => console.log("ghi " + f));
