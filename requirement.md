# 项目依赖说明 (requirement.md)

本文档列出 `job_ana/` 项目运行所需的全部 Python 依赖及系统依赖。

---

## Python 版本

- **最低版本**: Python 3.8
- **推荐版本**: Python 3.9+
- **测试版本**: Python 3.11.0rc1

---

## 必需依赖 (pip install)

| 库名 | 版本 | 用途 | 关联文件 |
|------|------|------|----------|
| `playwright` | 1.60.0 | 浏览器自动化，绕过前端 JS 加密、计算动态参数 | `crawl_51job_pw.py` |
| `requests` | 2.33.0 | HTTP 请求库，调用 51job API 接口 | `crawl_51job.py` |

### 一键安装命令

```bash
pip install playwright==1.60.0 requests==2.33.0
```

### 安装 Playwright 浏览器

```bash
# 下载 Chromium 浏览器（首次运行必需）
playwright install chromium
```

---

## 可选依赖

| 库名 | 版本 | 用途 | 关联文件 |
|------|------|------|----------|
| `openai` | 2.24.0 | LLM 过滤职位（`generate_markers.py` 的 `--llm-filter` 功能） | `generate_markers.py` |

### 安装可选依赖

```bash
pip install openai==2.24.0
```

---

## 系统依赖 (apt-get)

Playwright 在 Linux 环境下需要以下系统库（WSL/Debian/Ubuntu）：

```bash
sudo apt-get install -y \
    libnspr4 \
    libnss3 \
    libatk1.0-0 \
    libatk-bridge2.0-0 \
    libcups2 \
    libdrm2 \
    libxkbcommon0 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxrandr2 \
    libgbm1 \
    libpango-1.0-0 \
    libcairo2 \
    libasound2
```

---

## requirements.txt（可复制）

```text
playwright==1.60.0
requests==2.33.0
openai==2.24.0
```

---

## 已安装版本验证

```bash
python3 -c "import playwright, requests; print('playwright:', playwright.__version__); print('requests:', requests.__version__)"
```

预期输出：

```text
playwright: 1.60.0
requests: 2.33.0
```

---

## 项目文件清单

| 文件 | 必需依赖 | 用途 |
|------|----------|------|
| `crawl_51job.py` | `requests` | API 爬虫（部分接口需 sign） |
| `crawl_51job_pw.py` | `playwright` | 浏览器自动化爬虫（已支持翻页） |
| `generate_markers.py` | 标准库 + `openai`（可选） | 数据清洗、LBM 标记点生成 |
| `cookies.json` | — | Cookie 存储（用于登录态） |
| `export_cookie.js` | — | 浏览器控制台 Cookie 导出脚本 |
| `output/map_viewer.html` | — | 百度地图可视化页面 |
| `output/jobs_markers.json` | — | 标记点数据 |
| `output/*.json` | — | 抓取的原始数据 |

---

## 常见问题

### 1. `playwright install` 下载失败

国内网络环境可使用镜像：

```bash
export PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright
playwright install chromium
```

### 2. 启动浏览器报 `libnspr4.so` 错误

按上面"系统依赖"小节安装系统库。

### 3. `openai` 包未安装但要跑 `--llm-filter`

```bash
pip install openai==2.24.0
```

并设置环境变量：

```bash
export OPENAI_API_KEY=sk-xxxx
```

---

## 生成时间

生成日期：2026-06-07
生成方式：扫描 `*.py` 文件的 import 语句 + 验证已安装版本
