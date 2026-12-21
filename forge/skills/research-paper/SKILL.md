---
name: research-paper
description: 写/改学术论文、准备投稿（IEEE 会议格式、LaTeX、双盲匿名、arXiv 预印本、Zenodo/GitHub 复现包、rebuttal）时使用。
---
# 论文与投稿

## 作者与格式
- IEEE 论文署名用"名 姓"顺序（例如 Ada Lovelace）。单位、邮箱以用户最新提供为准（毕业后单位会变，先问或查记忆）。
- 严格用会议官方模板（IEEEtran conference）；页数限制含/不含参考文献要看 CFP，用 web_search 查当年 CFP 原文。
- 编译：`latexmk -pdf main.tex`；交付前检查 overfull hbox、未定义引用（`grep -n "undefined" main.log`）。

## 双盲
- 匿名版：去掉作者信息、致谢、自引改成第三人称、仓库链接换成匿名镜像（如 anonymous.4open.science），
  PDF 元数据也要清（`exiftool -all= paper.pdf` 或 hyperref 里 pdfauthor 置空）。
- 维护两个版本（anonymous / named）时，用同一份源码 + 开关宏，避免两份内容漂移。

## 复现包
- README 里给出一条命令就能复现主要结果；固定依赖版本；写清硬件/时间开销。
- GitHub 打 tag → Zenodo 自动存档得 DOI；论文里引用 DOI 而不是分支链接。

## 审稿与 rebuttal（会议）
- 会议结论用 7 档：Strong Accept / Accept / Weak Accept / Borderline / Weak Reject / Reject / Strong Reject；
  不用期刊的 Minor/Major Revision。
- rebuttal：逐条回应，先回答影响结论的关键质疑；给出可验证的新证据；有字数限制时按**英文单词**计数
  （连字符连接的词算 1 个）。

## 诚实底线
- 不编造引用、数据、实验结果。引用的论文要能查到（DOI/arXiv 号），查不到就不要写。
- 安全类研究只在自己部署的实例上做，按负责任披露流程处理发现。
