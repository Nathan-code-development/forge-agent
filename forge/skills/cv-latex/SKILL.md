---
name: cv-latex
description: 修改 LaTeX 简历（中英文、实习/研究生申请版）、把项目经历写进 CV、加照片、控制页数与排版时使用。
---
# LaTeX 简历

工具：`enable_tools(["docs"])`，用 latex_build 编译并检查页数，doc_inspect 读 PDF 核对内容。

## 硬性要求（用户反复强调过）
- **不超过 2 页**，排版不能乱：每次修改后 `latex_build(path, max_pages=2)`，看页数和 Overfull hbox。
- **pdflatex 一次就能编过**：交付前从干净目录编一次，确认不依赖本机特殊字体；中文用 `ctex` 宏包。
- 同时交付 `.tex` 和对应的 `.pdf`，多份简历（英文 / 中文 / 研究生申请版）改动要同步。
- 用户的措辞要求照写（例如到岗时间的写法），不要自作主张改语气。

## 写项目经历
- 体现能力：测试（设计了什么测试、覆盖什么）、修 bug（找到的根因）、优化（前后数据）。用数字：
  "Quiz generation failure 93% → 0% at 10 concurrent users"、"site-wide stall 6 min → 0"、
  "found and fixed 4 blocking cross-tenant leaks; 270 isolation checks, 0 failures"。
- 动词开头、一行一个成果；项目网址等信息以用户最新给的为准。

## 照片放右上角
```latex
\usepackage{graphicx}
% 姓名块与照片并排：
\begin{minipage}[t]{0.75\textwidth} ...姓名、联系方式... \end{minipage}\hfill
\begin{minipage}[t]{0.2\textwidth}\raggedleft
  \includegraphics[width=2.6cm,height=3.4cm,keepaspectratio]{photo.jpg}
\end{minipage}
```
图片放在 .tex 同目录；文件名不要有中文和空格；latex_build 报 "File not found" 就是路径问题。

## 压页数的顺序
先删重复/弱的条目 → 合并同类项 → 缩小段间距（`\vspace`、itemize 的 `itemsep`）→ 最后才动字号和页边距（正文不小于 10pt）。告诉用户删了什么。
