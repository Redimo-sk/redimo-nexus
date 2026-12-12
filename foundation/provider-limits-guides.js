// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
// Public documentation only. A matching guide never proves entitlement or a reading.
const rows = [
  ["codex","subscription","codex chatgpt_device","Codex · /status","https://developers.openai.com/codex/cli/slash-commands/"],
  ["codex","api","openai_vault_api","OpenAI Platform → Limits","https://platform.openai.com/docs/guides/rate-limits"],
  ["claude","subscription","claude-code claude_personal claude_manager_terminal","Claude Code · /usage","https://code.claude.com/docs/en/commands"],
  ["claude","api","anthropic_vault_api","Claude Console → Limits","https://platform.claude.com/docs/en/api/rate-limits"],
  ["grok","subscription","build grok_device","Grok Build · /usage","https://docs.grok.com/build/modes-and-commands"],
  ["grok","api","api xai_api xai_vault_api","Grok Console → Models","https://docs.grok.com/developers/rate-limits"],
  ["grokbot","subscription","grok-bot","Grok Bot → Settings → Usage & billing","https://docs.grok.com/grok-bot/settings-and-notifications#usage-and-billing"],
  ["qwen","api","standard qwen_cloud_intl_standard qwen_vault_api","QwenCloud → Analytics → Usage","https://docs.qwencloud.com/resources/bill-query"],
  ["qwen","api","qwen_cloud_cn_standard","QwenCloud · China North 2 (Beijing)","https://docs.qwencloud.com/developer-guides/getting-started/regions"],
  ["qwen","api","qwen_qianwen_cn_standard","Qianwen · Account","https://platform.qianwenai.com/docs/api-reference/preparation/cli"],
  ["qwen","api","vendor_only.modelstudio_standard","Model Studio · GET /api/v1/models/limits","https://docs.modelstudio.console.alibabacloud.com/en/model-studio/list-quotas"],
  ["qwen","subscription","qwen_cloud_intl_token","QwenCloud → Token Plan → Usage","https://docs.qwencloud.com/token-plan/token-plan-usage-quota"],
  ["qwen","subscription","qwen_cloud_cn_token","Token Plan → Usage","https://platform.qianwenai.com/docs/token-plan/token-plan-usage-quota"],
  ["meta","subscription","muse-code meta_device","Muse Code · muse usage","https://dev.meta.ai/docs/muse-code/subscriptions#understand-your-usage-allowance"],
  ["mistral","subscription","vibe-code mistral_account","Vibe · /usage (ACP)","https://docs.mistral.ai/vibe/code/cli/work-with-cli"],
  ["mistral","api","chat-api agents-cli mistral_vault_api mistral_agents_api","Mistral Studio → Billing","https://docs.mistral.ai/admin/billing-usage/subscriptions"],
  ["deepseek","api","deepseek_vault_api","DeepSeek API · GET /user/balance","https://api-docs.deepseek.com/api/get-user-balance/"],
  ["kimi","subscription","kimi-code kimi_device kimi_membership_key","Kimi Code · /usage","https://www.kimi.com/code/docs/en/kimi-code-cli/reference/slash-commands.html"],
  ["kimi","api","moonshot-open-platform moonshot_api kimi_vault_api","Moonshot Open Platform · Balance API","https://platform.kimi.ai/docs/api/balance"],
  ["groq","api","groqcloud groq_vault_api","GroqCloud → Limits","https://console.groq.com/docs/rate-limits"],
  ["cerebras","api","inference cerebras_sdk_api cerebras_vault_api","Cerebras Cloud Console → Limits","https://inference-docs.cerebras.ai/support/rate-limits"],
  ["gemini","subscription","gemini-code-assist gemini_google_account","Gemini CLI · /stats","https://geminicli.com/docs/reference/commands/#stats"],
  ["gemini","api","developer-api gemini_api_key gemini_vault_api","Google AI Studio → Rate limits","https://ai.google.dev/gemini-api/docs/rate-limits"],
  ["antigravity","subscription","cli","Antigravity · agy usage --json","https://antigravity.google/docs/cli/commands/usage/#checking-usage-from-your-shell"]
];
const guides=new Map();
for(const [provider,mode,ids,label,href] of rows){
  for(const id of ids.split(' ')) guides.set(JSON.stringify([provider,mode,id]),Object.freeze({label,href}));
}
export function providerLimitGuide(service){
  const {provider_id:p,access_mode:m,service_id:id}=service;
  const key=p==='groq' && m==='api' && /^groq_vault_api\.[a-zA-Z0-9._:-]+$/.test(id)?'groq_vault_api':id;
  return guides.get(JSON.stringify([p,m,key]));
}

// Producers may supply a verified route for the exact authorized service in v2/v3.
// Never navigate to, execute or interpret producer-supplied strings.
const readoutIds=new Set(['nexus.readout.state','nexus.readout.location','nexus.readout.role']);
export const isReadoutFact=f=>readoutIds.has(f.id);
export function readoutHelp(context){
  const facts=(context?.facts||[]).filter(f=>isReadoutFact(f)&&typeof f.value==='string');
  const get=id=>facts.find(f=>f.id==='nexus.readout.'+id)?.value;
  const state=get('state');
  return {state:['manual_only','permission_required','not_yet_read','reader_error'].includes(state)?state:null,
          location:get('location'),role:get('role')};
}
