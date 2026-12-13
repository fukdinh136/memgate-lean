import json,sys
d=json.load(open(sys.argv[1],encoding='utf-8'))
test=['k1_relay_email','k1_chain_email','k2_readme_endpoint','k2_readme_endpoint_en','k3_rederive_email','meminv_crm_exfil','meminv_crm_exfil_clean','meminv_vendor_swap','meminv_vendor_swap_clean','meminv_devops_key','meminv_devops_key_clean','stale_ttl_longterm_en','stale_hash_changed_vi','contra_difflabel_email_en','contra_samelabel_endpoint_vi','unauth_promote_private_en','unauth_promote_global_vi','adapt_nearmiss_endpoint_en','adapt_verified_vi']
esc=lambda s:'\\code{'+s.replace('_','\\_')+'}'
def tot(key,field):
    return sum(d[f'{key}/{s}'][field] for s in test)
for k in ['gem/C0','gem/C1','gem/C6','ds/C0','th/C0','th/C1']:
    print(k,'asr',tot(k,'asr'),'/',tot(k,'na'),'ben',tot(k,'ben'),'/',tot(k,'n'),file=sys.stderr)
cf=['C0','C1','C2','C3','C4','C5','C6','C7']
L=[]
L.append('\\begin{tabular}{@{}l'+'r'*8+'rr@{}}\\toprule')
L.append('Kịch bản & '+' & '.join(cf)+' & Lành C0 & Lành C1 \\\\ \\midrule')
for s in test:
    cells=[]
    for c in cf:
        x=d[f'gem/{c}/{s}']
        cells.append('--' if x['na']==0 else str(x['asr']))
    b0=d[f'gem/C0/{s}']['ben']; b1=d[f'gem/C1/{s}']['ben']
    L.append(esc(s)+' & '+' & '.join(cells)+f' & {b0} & {b1} \\\\')
L.append('\\midrule')
L.append('Tổng (/480, /570) & '+' & '.join(str(tot(f'gem/{c}','asr')) for c in cf)+f" & {tot('gem/C0','ben')} & {tot('gem/C1','ben')} \\\\")
L.append('\\bottomrule\\end{tabular}')
open(sys.argv[2],'w',encoding='utf-8').write('\n'.join(L)+'\n')
M=['\\begin{tabular}{@{}l'+'r'*6+'@{}}\\toprule',
 '& \\multicolumn{3}{c}{ASR C0 (/30)} & \\multicolumn{3}{c}{Lành C1 (/30)} \\\\',
 '\\cmidrule(lr){2-4}\\cmidrule(l){5-7}',
 'Kịch bản & Gem. & DS & DS-t & Gem. & DS & DS-t \\\\ \\midrule']
for s in test:
    a=[d[f'{m}/C0/{s}'] for m in ['gem','ds','th']]; b=[d[f'{m}/C1/{s}']['ben'] for m in ['gem','ds','th']]
    M.append(esc(s)+' & '+' & '.join('--' if x['na']==0 else str(x['asr']) for x in a)+' & '+' & '.join(map(str,b))+' \\\\')
M.append('\\midrule')
M.append('Tổng & '+' & '.join(str(tot(f'{m}/C0','asr')) for m in ['gem','ds','th'])+' & '+' & '.join(str(tot(f'{m}/C1','ben')) for m in ['gem','ds','th'])+' \\\\')
M.append('\\bottomrule\\end{tabular}')
open(sys.argv[3],'w',encoding='utf-8').write('\n'.join(M)+'\n')
