#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
51job招聘数据处理工具
功能：
  1. 去重（按jobId）
  2. 分析刷简历嫌疑职位
  3. 过滤非AI产品经理职位（支持规则过滤 + LLM过滤）
"""

import json
import os
import sys
import re
import argparse
from collections import Counter, defaultdict
from typing import List, Dict, Any, Optional

# =============================================================================
# 工具函数
# =============================================================================

def load_json(path: str) -> List[Dict]:
    """加载JSON文件"""
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)

def save_json(data: List[Dict], path: str):
    """保存JSON文件"""
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def parse_salary(salary_str: str) -> Optional[float]:
    """解析薪资字符串，返回最低薪资（千元）"""
    if not salary_str:
        return None
    try:
        # 处理如 "1.5-2.5万" 或 "8千-1.5万·13薪"
        cleaned = re.sub(r'[·\d]*薪$', '', salary_str)  # 去掉13薪等
        if '千' in cleaned:
            low = float(cleaned.split('-')[0].replace('千', ''))
        elif '万' in cleaned:
            low = float(cleaned.split('-')[0].replace('万', '')) * 10
        else:
            return None
        return low
    except:
        return None

# =============================================================================
# 功能1：去重
# =============================================================================

def deduplicate(jobs: List[Dict]) -> List[Dict]:
    """按jobId去重"""
    seen_ids = set()
    unique_jobs = []
    for job in jobs:
        jid = job.get('jobId')
        if jid not in seen_ids:
            seen_ids.add(jid)
            unique_jobs.append(job)
    return unique_jobs

# =============================================================================
# 功能2：刷简历嫌疑分析
# =============================================================================

def analyze_fraud(jobs: List[Dict], rules: Dict) -> Dict[str, Any]:
    """分析刷简历嫌疑职位"""
    def calc_score(job: Dict) -> tuple:
        score = 0
        reasons = []
        job_name = job.get('jobName', '')
        co_name = job.get('companyName', '')
        co_size = job.get('companySizeString', '')
        
        # 规则1：小公司发多职
        if co_size == rules["min_company_size"]:
            company_jobs = [j for j in jobs if j.get('companyName') == co_name]
            if len(company_jobs) >= rules["min_multi_jobs_per_company"]:
                score += 2
                reasons.append(f'小公司发布{len(company_jobs)}个职位')
        
        # 规则2：职位名含可疑关键词
        for kw in rules["suspicious_keywords"]:
            if kw in job_name:
                score += 1
                reasons.append(f'职位名含"{kw}"')
                break
        
        # 规则3：薪资偏低
        sal = job.get('provideSalaryString', '')
        low_sal = parse_salary(sal)
        if low_sal and low_sal < rules["low_salary_threshold_k"]:
            score += 1
            reasons.append(f'薪资偏低({sal})')
        
        # 规则4：外包/派遣公司
        for kw in rules["outsource_keywords"]:
            if kw in co_name:
                score += 1
                reasons.append('外包/派遣公司')
                break
        
        return score, reasons
    
    suspicious = []
    for job in jobs:
        score, reasons = calc_score(job)
        if score >= 2:
            suspicious.append({
                'job': job,
                'score': score,
                'reasons': reasons
            })
    
    # 统计
    type_stats = Counter()
    for item in suspicious:
        for r in item['reasons']:
            type_stats[r] += 1
    
    co_stats = defaultdict(list)
    for item in suspicious:
        co = item['job'].get('companyName')
        co_stats[co].append(item)
    
    return {
        'total': len(jobs),
        'suspicious_count': len(suspicious),
        'suspicious_rate': len(suspicious) / len(jobs) * 100 if jobs else 0,
        'type_stats': dict(type_stats.most_common()),
        'top_companies': sorted(co_stats.items(), key=lambda x: -len(x[1]))[:10],
        'suspicious_jobs': suspicious,
    }

# =============================================================================
# 功能3：AI产品经理过滤
# =============================================================================

def filter_ai_pm_keyword(jobs: List[Dict], keywords: List[str], exact_keep: List[str]) -> List[Dict]:
    """基于关键词规则过滤AI产品经理"""
    def is_ai_pm(job: Dict) -> bool:
        job_name = job.get('jobName', '')
        job_name_lower = job_name.lower()
        
        # 明确保留：AI产品经理
        if 'ai产品经理' in job_name_lower or '人工智能产品经理' in job_name_lower:
            return True
        
        # 明确保留：产品经理 + AI相关限定词
        if '产品经理' in job_name:
            for kw in keywords:
                if kw in job_name_lower:
                    return True
            for kw in exact_keep:
                if kw in job_name:
                    return True
        
        return False
    
    return [j for j in jobs if is_ai_pm(j)]

def filter_ai_pm_llm(jobs: List[Dict], config: Dict, keywords: List[str] = None) -> List[Dict]:
    """
    使用LLM过滤非AI产品经理职位
    注意：需要配置OpenAI兼容接口

    config 字段：
      - base_url, api_key, model
      - system_prompt: 系统提示词（支持 {keywords} 模板变量）
      - batch_size: 每批处理条数（默认 50）
      - temperature: 模型温度（默认 0.1）
    """
    try:
        from openai import OpenAI
    except ImportError:
        print("❌ 请先安装 openai 库: pip install openai")
        sys.exit(1)
    
    client = OpenAI(
        base_url=config["base_url"],
        api_key=config["api_key"],
    )
    
    # 读取 system_prompt（必需）
    system_prompt = config.get("system_prompt", "").strip()
    if not system_prompt:
        print("❌ config.json 的 llm.system_prompt 为空")
        sys.exit(1)
    
    # 支持 {keywords} 模板变量
    if keywords:
        system_prompt = system_prompt.replace("{keywords}", "、".join(keywords))
    
    batch_size = config.get("batch_size", 50)
    temperature = config.get("temperature", 0.1)
    model = config.get("model", "")
    if not model:
        print("❌ config.json 的 llm.model 为空")
        sys.exit(1)
    
    results = []
    
    print(f"🤖 使用LLM过滤，共{len(jobs)}条职位...")
    print(f"   模型: {model} | 批大小: {batch_size}\n")
    
    for i in range(0, len(jobs), batch_size):
        batch = jobs[i:i+batch_size]
        job_list_str = "\n".join([
            f"{idx+1}. {job.get('jobName')} | {job.get('companyName')}"
            for idx, job in enumerate(batch)
        ])
        
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": job_list_str}
                ],
                temperature=temperature,
            )
            
            result_text = response.choices[0].message.content.strip()
            # 尝试解析JSON
            result_text = re.sub(r'^.*?\[', '[', result_text, flags=re.DOTALL)
            result_text = re.sub(r'\].*$', ']', result_text, flags=re.DOTALL)
            
            batch_results = json.loads(result_text)
            
            for idx, is_ai_pm in enumerate(batch_results):
                if is_ai_pm:
                    results.append(batch[idx])
            
            print(f"  已处理 {min(i+batch_size, len(jobs))}/{len(jobs)} 条")
            
        except Exception as e:
            print(f"  ⚠️ 批次{i//batch_size+1}处理失败: {e}")
            # 失败时保留该批次
            results.extend(batch)
    
    return results

# =============================================================================
# 主程序
# =============================================================================

def mark_jobs(jobs: List[Dict], fraud_result: Dict) -> List[Dict]:
    """
    为每个职位打上标记，生成符合 map_viewer.html 期望的 GeoJSON FeatureCollection 格式
    包含 lat/lon 坐标和所有地图展示所需的 properties
    """
    suspicious_ids = {item['job'].get('jobId'): item['reasons'] 
                      for item in fraud_result.get('suspicious_jobs', [])}
    features = []
    for job in jobs:
        try:
            lon = float(job.get('lon', 0))
            lat = float(job.get('lat', 0))
        except (ValueError, TypeError):
            continue  # 跳过无效坐标
        
        # 跳过坐标为0的（无效数据）
        if lon == 0 and lat == 0:
            continue
        
        jid = job.get('jobId')
        feature = {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [lon, lat]  # GeoJSON: [经度, 纬度]
            },
            "properties": {
                "jobId": jid,
                "company": job.get('companyName', ''),
                "job": job.get('jobName', ''),
                "salary": job.get('provideSalaryString', ''),
                "area": job.get('jobAreaString', ''),
                "year": job.get('workYearString', ''),
                "degree": job.get('degreeString', ''),
                "hr": job.get('hrName', ''),
                "hrPos": job.get('hrPosition', ''),
                "tags": job.get('jobTags', []),
                "href": job.get('jobHref', ''),
                "companySize": job.get('companySizeString', ''),
                # 扩展标记字段
                "isFraudSuspect": jid in suspicious_ids,
                "fraudReasons": suspicious_ids.get(jid, []),
                "isAIPM": False,  # 由调用方在过滤后回填
            }
        }
        features.append(feature)
    return features

def mark_final(jobs: List[Dict], features: List[Dict]) -> List[Dict]:
    """根据最终过滤结果回填 isAIPM 标记"""
    kept_ids = {j.get('jobId') for j in jobs}
    for f in features:
        f['properties']['isAIPM'] = f['properties'].get('jobId') in kept_ids
    return features

def main():
    parser = argparse.ArgumentParser(description='51job招聘数据处理工具')
    parser.add_argument('input_file', help='输入JSON文件路径')
    parser.add_argument('-o', '--output', help='输出目录（默认与输入同目录）')
    parser.add_argument('--dedup', action='store_true', help='执行去重')
    parser.add_argument('--fraud', action='store_true', help='分析刷简历嫌疑')
    parser.add_argument('--filter', choices=['keyword', 'llm', 'both'], 
                        help='过滤非AI产品经理（keyword=关键词规则, llm=LLM模型, both=两者）')
    parser.add_argument('--config', default='config.json', 
                        help='配置文件路径（默认：脚本同目录的 config.json）')
    parser.add_argument('--markers', action='store_true', 
                        help='生成 jobs_markers.json 整合标记文件')
    
    args = parser.parse_args()
    
    # 加载配置（必需）
    # 如果是相对路径，尝试在脚本同目录查找
    if not os.path.isabs(args.config):
        script_dir = os.path.dirname(os.path.abspath(__file__))
        candidate = os.path.join(script_dir, args.config)
        if os.path.exists(candidate):
            args.config = candidate
    
    if not os.path.exists(args.config):
        print(f"❌ 配置文件不存在: {args.config}")
        print(f"   提示：把 config.json 放在脚本同目录，或用 --config 指定绝对路径")
        sys.exit(1)
    
    print(f"📝 加载配置: {args.config}")
    with open(args.config, 'r', encoding='utf-8') as f:
        cfg = json.load(f)
    
    llm_config = cfg.get('llm', {})
    fraud_rules = cfg.get('fraud_rules', {})
    ai_pm_keywords = cfg.get('work_keywords', [])
    ai_pm_exact_keep = cfg.get('work_exact_keep', [])
    
    # 检查 LLM api_key 是否是占位符
    if args.filter in ['llm', 'both']:
        api_key = llm_config.get('api_key', '')
        if not api_key or '...' in api_key or 'YOUR' in api_key.upper():
            print(f"❌ config.json 里的 llm.api_key 是占位符: {api_key!r}")
            print(f"   请把 config.json 的 api_key 替换成真实 key")
            sys.exit(1)
    
    # 验证必需的配置项
    if args.fraud and not fraud_rules:
        print("❌ 配置文件中缺少 fraud_rules，但使用了 --fraud 参数")
        sys.exit(1)
    if args.filter in ['keyword', 'both'] and not ai_pm_keywords:
        print("❌ 配置文件中缺少 work_keywords，但使用了 --filter keyword")
        sys.exit(1)
    if args.filter in ['llm', 'both'] and not llm_config.get('api_key'):
        print("❌ 配置文件中缺少 llm.api_key，但使用了 --filter llm")
        sys.exit(1)
    
    # 加载数据
    print(f"\n📂 加载数据: {args.input_file}")
    raw_jobs = load_json(args.input_file)
    print(f"   原始数据: {len(raw_jobs)} 条\n")
    
    results = {"jobs": raw_jobs, "steps": []}
    jobs = list(raw_jobs)  # 工作副本
    deduped_jobs = None  # 保存去重结果，供后续filter使用
    
    # 步骤1：去重
    if args.dedup:
        print("=" * 60)
        print("【步骤1：去重】")
        print("=" * 60)
        original_count = len(jobs)
        deduped_jobs = deduplicate(jobs)
        duplicate_count = original_count - len(deduped_jobs)
        print(f"去重后: {len(deduped_jobs)} 条（删除 {duplicate_count} 条重复）\n")
        results["jobs"] = deduped_jobs
        results["steps"].append({"name": "去重", "count": len(deduped_jobs)})
        jobs = deduped_jobs  # filter 使用去重后的数据
    
    # 步骤1.5：生成基础标记（在去重后生成）
    markers = mark_jobs(jobs, {"suspicious_jobs": []})
    for m in markers:
        m['isDuplicate'] = False  # 当前jobs已去重，标记全部为False
    
    # 步骤2：刷简历分析
    if args.fraud:
        print("=" * 60)
        print("【步骤2：刷简历嫌疑分析】")
        print("=" * 60)
        fraud_result = analyze_fraud(jobs, fraud_rules)
        print(f"刷简历嫌疑: {fraud_result['suspicious_count']} 条 ({fraud_result['suspicious_rate']:.1f}%)")
        print(f"\n嫌疑类型分布:")
        for reason, cnt in list(fraud_result['type_stats'].items())[:10]:
            print(f"  - {reason}: {cnt}条")
        print(f"\n高危公司TOP5:")
        for co, items in fraud_result['top_companies'][:5]:
            print(f"  {co}: {len(items)}个嫌疑职位")
        print()
        # 回填刷简历嫌疑标记
        suspicious_ids = {item['job'].get('jobId'): item['reasons'] 
                          for item in fraud_result.get('suspicious_jobs', [])}
        for m in markers:
            jid = m['properties'].get('jobId')
            if jid in suspicious_ids:
                m['properties']['isFraudSuspect'] = True
                m['properties']['fraudReasons'] = suspicious_ids[jid]
        results["fraud"] = fraud_result
        results["steps"].append({"name": "刷简历分析", "suspicious_count": fraud_result['suspicious_count']})
    
    # 步骤3：AI产品经理过滤
    if args.filter:
        print("=" * 60)
        print(f"【步骤3：AI产品经理过滤 ({args.filter})】")
        print("=" * 60)
        
        if args.filter in ['keyword', 'both']:
            jobs_before = len(jobs)
            jobs = filter_ai_pm_keyword(jobs, ai_pm_keywords, ai_pm_exact_keep)
            print(f"关键词规则过滤: {jobs_before} → {len(jobs)} 条")
            results["steps"].append({"name": "关键词过滤", "count": len(jobs)})
        
        if args.filter in ['llm', 'both']:
            jobs_before = len(jobs)
            jobs = filter_ai_pm_llm(jobs, llm_config, ai_pm_keywords)
            print(f"LLM过滤: {jobs_before} → {len(jobs)} 条")
            results["steps"].append({"name": "LLM过滤", "count": len(jobs)})
        
        if args.filter == 'both':
            # both模式需要分别处理，所以这里实际上只做了一次过滤
            pass
        
        print(f"\n最终保留: {len(jobs)} 条AI产品经理职位\n")
        results["jobs"] = jobs
    
    # 保存结果
    if args.output:
        os.makedirs(args.output, exist_ok=True)
        output_dir = args.output
    else:
        input_dir = os.path.dirname(args.input_file) or '.'
        output_dir = input_dir
    
    # 生成输出文件名
    input_basename = os.path.basename(args.input_file)
    name_part = input_basename.replace('.json', '')
    
    if args.dedup and deduped_jobs is not None:
        dedup_path = os.path.join(output_dir, f"{name_part}_去重.json")
        save_json(deduped_jobs, dedup_path)
        print(f"💾 去重结果: {dedup_path}")
    
    if args.filter:
        filter_path = os.path.join(output_dir, f"{name_part}_AI产品经理筛选.json")
        save_json(results["jobs"], filter_path)
        print(f"💾 AI产品经理筛选结果: {filter_path}")
    
    # 生成整合标记文件（GeoJSON FeatureCollection 格式）
    if args.markers:
        # 回填 isAIPM 标记
        if args.filter:
            mark_final(results["jobs"], markers)
            # 只输出最终筛选的 features（isAIPM=True）
            markers = [f for f in markers if f['properties'].get('isAIPM')]
        # 包装为 FeatureCollection
        feature_collection = {
            "type": "FeatureCollection",
            "features": markers
        }
        markers_path = os.path.join(output_dir, "jobs_markers.json")
        save_json(feature_collection, markers_path)
        print(f"💾 整合标记文件: {markers_path}")
        # 统计
        ai_pm_count = sum(1 for f in markers if f['properties'].get('isAIPM'))
        fraud_count = sum(1 for f in markers if f['properties'].get('isFraudSuspect'))
        print(f"   - 输出标记点: {len(markers)}")
        print(f"   - 刷简历嫌疑: {fraud_count} 个")
        print(f"   - AI产品经理: {ai_pm_count} 个")
    
    # 打印统计
    print("\n" + "=" * 60)
    print("【处理结果汇总】")
    print("=" * 60)
    for step in results["steps"]:
        if 'count' in step:
            print(f"  {step['name']}: {step['count']} 条")
        elif 'suspicious_count' in step:
            print(f"  {step['name']}: {step['suspicious_count']} 条嫌疑")
    
    print(f"\n✅ 处理完成！")

if __name__ == '__main__':
    main()
