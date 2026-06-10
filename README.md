# job_ana - 51job招聘数据分析工具

## 项目简介

本项目用于爬取51job（前程无忧）招聘数据，进行去重、刷简历嫌疑分析、AI职位筛选，并在百度地图上可视化展示。

## 环境要求

- Python 3.8+
- 安装依赖：`pip install -r requirements.txt`
- 安装Playwright浏览器：`playwright install chromium`

## 文件说明

| 文件 | 说明 |
|------|------|
| `crawl_51job_pw.py` | Playwright自动化爬虫（推荐） |
| `crawl_51job.py` | 基于requests的API爬虫（需手动输入sign） |
| `generate_markers.py` | 数据处理工具：去重、刷简历分析、AI职位筛选、生成地图标记 |
| `config.json` | 配置文件（LLM API、过滤规则、关键词） |
| `cookies.json` | Cookie文件（从浏览器复制） |
| `output/` | 输出目录 |

## 使用流程

### 1. 配置Cookie

1. 浏览器登录 https://www.51job.com
2. F12打开开发者工具 → Application → Cookies → 51job.com
3. 复制所有cookie，保存到 `cookies.json`

### 2. 爬取数据

```bash
# 单次搜索（第1页）
python crawl_51job_pw.py search "AI产品经理" 040000

# 搜索并翻页5页
python crawl_51job_pw.py search "AI产品经理" 040000 5

# 搜索并翻完所有页
python crawl_51job_pw.py search "AI产品经理" 040000 0
```

### 3. 数据处理

```bash
# 去重 + 刷简历分析 + 关键词过滤 + 生成标记文件
python generate_markers.py output/jobs_xxx.json --dedup --fraud --filter keyword --markers --config config.json

# 去重 + 刷简历分析 + LLM过滤 + 生成标记文件
python generate_markers.py output/jobs_xxx.json --dedup --fraud --filter llm --markers --config config.json

# 完整流程：去重 + 刷简历分析 + 关键词过滤 + LLM过滤 + 生成标记文件
python generate_markers.py output/jobs_xxx.json --dedup --fraud --filter both --markers --config config.json
```

### 4. 查看地图

#### 方法一：双击运行（推荐）

双击 `output/runserver.bat`，然后在浏览器打开：

```
http://localhost:8080/map_viewer.html
```

#### 方法二：手动启动

```bash
cd output
python -m http.server 8080
```

然后在浏览器打开 `http://localhost:8080/map_viewer.html`

## 地图功能

- 📍 左侧显示所有职位标记点
- 点击地图标记 → 弹出职位详情窗口
- 点击右侧公司卡片 → 地图自动定位到该公司
- 底部显示统计信息（公司总数、标记点数）

## 配置文件说明

`config.json` 包含以下字段：

- `llm`: LLM API配置（base_url, api_key, model, system_prompt）
- `fraud_rules`: 刷简历嫌疑判断规则
- `work_keywords`: AI职位关键词列表
- `work_exact_keep`: 精确匹配保留词

## 注意事项

1. `config.json` 中的 `api_key` 需要替换为真实API密钥
2. 爬取频率不宜过快，建议每页间隔1.5秒以上
3. 地图需要联网加载百度地图API
