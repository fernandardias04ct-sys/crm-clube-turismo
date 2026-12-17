import csv, io, unicodedata, zipfile, base64
from flask import send_file
from decimal import Decimal
import os, psycopg, json, secrets, hmac, hashlib
from psycopg.rows import dict_row
from contextlib import contextmanager
from flask import Flask, request, session, redirect, render_template_string, abort, Response, flash, url_for
app=Flask(__name__); app.secret_key=os.environ['SECRET_KEY']; app.config.update(SESSION_COOKIE_NAME="clube_crm_session_v2", SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', MAX_CONTENT_LENGTH=27*1024*1024)
DB=os.environ['DATABASE_URL']
COMMERCIAL_ATTACHMENT_MODULES=('Clientes','Reservas','Pós-venda')
COMMERCIAL_MODULES=('Clientes','Funil','Reservas','Pós-venda')
COMMERCIAL_CREATE_MODULES=('Clientes','Funil')
COMMERCIAL_EDIT_FIELDS={
 'Clientes':('Nome','WhatsApp','E-mail','CPF','Passaporte','Validade do passaporte','Nascimento','Cidade','Destino','Observações','Preferências','Autorização ofertas WhatsApp'),
 'Funil':('Destino','Etapa','Valor','Próximo contato','Ida','Volta','Localizador','Data da venda','Observações'),
 'Reservas':('Destino','Localizador','Ida','Volta','Observações','Operadora','Hotel','Endereço do hotel','Localizador do hotel','Quarto','Regime','Check-in','Check-out','Aéreo','Localizador aéreo','Serviços','Seguro viagem','Política de cancelamento'),
 'Pós-venda':('Data','Etapa','Observações'),
}
COMMERCIAL_MENU=COMMERCIAL_MODULES+('Carteira de clientes','Ranking de vendas','Aniversários')
COMMERCIAL_READ_ENDPOINTS={'voucher_summary','home','logout','shared_download','get_post_pdf','sales_refresh','funnel_voucher_status','funnel_voucher'}
COMMERCIAL_WRITE_ENDPOINTS={'shared_upload','read_saved_attachment','booking_pdf','save','funnel_move','funnel_voucher'}
modules={'Clientes': 'Nome,WhatsApp,E-mail,Destino,Observações,Cidade,Criado em,ID original,Nascimento,Observações originais,Origem backup,Preferências,Usuário original', 'Funil': 'Cliente,Destino,Etapa,Valor,Próximo contato', 'Cotações': 'Cliente,Destino,Ida,Volta,Hotel,Aéreo,Passageiros,Valor,Serviços', 'Pacotes': 'Nome,Destino,Valor,Descrição', 'Reservas': 'Cliente,Destino,Localizador,Ida,Volta,Valor,Situação,Atualizado em,Criado em,Data da venda,Etapa original,ID cliente original,ID original,Ida original,Observações,Observações originais,Origem backup,Passageiros,Usuário original,Volta original', 'Financeiro': 'Descrição,Tipo,Valor,Vencimento,Situação', 'Agenda': 'Compromisso,Data,Horário,Observações', 'Marketing': 'Campanha,Mensagem,Data', 'Pós-venda': 'Cliente,Data,Etapa,Observações,Criado em,ID cliente original,ID negociação original,ID original,Origem backup,Texto original,Usuário original', 'Documentos': 'Cliente,Tipo,Referência,Observações,Criado em,Código,Descrição original,ID arquivo original,ID negociação original,ID original,Link,Nome do arquivo,Observação original,Origem backup,Passageiro,Tipo original,Usuário original', 'Fornecedores': 'Nome,Contato,E-mail,Observações', 'Automações': 'Nome,Gatilho,Ação,Situação', 'Metas': 'Nome,Valor,Período'}
modules['Funil']+=',Ida,Volta,Localizador,Data da venda,Observações'
modules['Pós-venda']+=',Localizador,Destino,Operadora,Ida,Volta'
modules['Leads']='Nome,WhatsApp,Destino,Tipo,Data da viagem,Viajantes,Orçamento,Origem,Classificação,Etapa,Próximo contato,Consentimento em,Criado em'
modules['Clientes']+=',Autorização ofertas WhatsApp,CPF,Passaporte,Validade do passaporte'
modules['Reservas']+=',Operadora,Hotel,Endereço do hotel,Localizador do hotel,Quarto,Regime,Check-in,Check-out,Aéreo,Localizador aéreo,Serviços,Seguro viagem,Política de cancelamento'
modules['Leads']+=',Autorização ofertas WhatsApp'

# Individual module/action grants. NULL = defaults; [] = deliberately no access.
# The role still determines portfolio scope and protects administrative operations.
PERMISSION_MODULES=('Dashboard','Central de leads','Clientes','Funil','Reservas','Financeiro','Marketing','Pós-venda','Documentos','Automações','Metas','Leads','Importar reserva PDF','Aniversários','WhatsApp','IA','Relatórios','Ranking de vendas','Carteira de clientes','Configurações')
PERMISSION_ACTIONS=(
 ('Arquivos','enviar','Anexar arquivos comuns'),('Arquivos','baixar','Baixar documentos e vouchers'),
 ('Voucher','importar','Ler, conferir e integrar vouchers (atualiza as fichas vinculadas)'),
 ('Funil','mover','Movimentar etapas do atendimento'),('Funil','fechar','Fechar vendas e gerar reservas'),
 ('Aniversários','editar','Registrar aniversários e presentes'),
 ('WhatsApp','enviar','Registrar disparos e confirmações'))
def permission_catalog(role):
 if role not in ('agent','commercial'):return []
 visible=COMMERCIAL_MENU if role=='commercial' else tuple(m for m in PERMISSION_MODULES if m!='Carteira de clientes')
 groups=[]
 for m in visible:
  options=[(m+':ver','Visualizar módulo')]
  if m in modules and m not in ('Cotações','Pacotes','Agenda','Fornecedores'):
   if role=='agent' or m in COMMERCIAL_CREATE_MODULES:options.append((m+':criar','Cadastrar novos registros'))
   if role=='agent' or m in COMMERCIAL_EDIT_FIELDS:options.append((m+':editar','Editar registros'))
  options.extend((m+':'+a,label) for group,a,label in PERMISSION_ACTIONS if group==m and (role=='agent' or m!='Aniversários'))
  groups.append((m,options))
 for group in ('Arquivos','Voucher'):
  groups.append((group,[(group+':'+a,label) for g,a,label in PERMISSION_ACTIONS if g==group]))
 return groups
def permission_defaults(role):
 return {key for _,options in permission_catalog(role) for key,_ in options}
def effective_permissions(role,raw=None):
 allowed=permission_defaults(role)
 if raw is None:return allowed
 try:
  vals=json.loads(raw) if isinstance(raw,str) else raw
  return allowed.intersection(x for x in vals if isinstance(x,str)) if isinstance(vals,list) else set()
 except (ValueError,TypeError):return set()
def permission_has(role,raw,key):
 if role=='admin':return True
 allowed=effective_permissions(role,raw)
 if key not in allowed:return False
 group,action=key.rsplit(':',1)
 if group in PERMISSION_MODULES and action!='ver' and group+':ver' not in allowed:return False
 if key=='Funil:fechar' and 'Reservas:ver' not in allowed:return False
 if key=='Voucher:importar' and 'Reservas:ver' not in allowed:return False
 return True
def can(key):
 return permission_has(session.get('role'),session.get('permissions'),key)
def require_permission(*keys):
 if not all(can(k) for k in keys):abort(403)
def can_any(*keys):
 return any(can(k) for k in keys)
def visible_menu():
 role=session.get('role')
 menu=(list(COMMERCIAL_MENU) if role=='commercial' else ['Dashboard','Central de leads']+[k for k in modules if k not in HIDDEN_MODULES]+['Importar reserva PDF','Aniversários','WhatsApp','IA','Relatórios','Ranking de vendas']+(['Vendedores','Carteira de clientes','Importar arquivos','Backup do Sistema','Atualizar cadastros'] if role=='admin' else [])+['Configurações'])
 return [m for m in menu if can(m+':ver') and (m!='Importar reserva PDF' or can('Voucher:importar'))]
def voucher_context_allowed(role,raw,context):
 return (permission_has(role,raw,'Voucher:importar') and permission_has(role,raw,'Arquivos:enviar') and
         permission_has(role,raw,'Funil:fechar') and
         permission_has(role,raw,'Funil:'+('editar' if context.get('id') else 'criar')))
def require_voucher_context(context):
 if not voucher_context_allowed(session.get('role'),session.get('permissions'),context):abort(403)
def enforce_permissions():
 if session.get('role')=='admin':return
 e=request.endpoint
 if e in (None,'logout'):return
 if e=='home':
  m=request.args.get('m')
  if not m:return
  require_permission(m+':ver')
  if 'new' in request.args:require_permission(m+':criar')
  if 'edit' in request.args:require_permission(m+':editar')
  if request.args.get('closing'):require_permission('Funil:fechar')
  if request.args.get('review'):require_permission('Voucher:importar')
  return
 if e=='voucher_summary':require_permission('Arquivos:baixar')
 elif e=='save':
  m=request.form.get('module','')
  require_permission(m+':editar' if request.form.get('id',type=int) else m+':criar')
 elif e=='funnel_move':
  require_permission('Funil:ver')
  if request.form.get('action')=='close' or request.form.get('stage')=='Fechamento':
   require_permission('Funil:fechar','Funil:editar')
  else:require_permission('Funil:mover')
 elif e=='shared_upload':
  require_permission('Arquivos:enviar',request.form.get('return_module','Documentos')+':ver')
  if request.form.get('auto_booking')=='1':require_permission('Voucher:importar')
 elif e in ('shared_download','get_post_pdf'):
  require_permission('Arquivos:baixar')
  if not can_any(*(m+':ver' for m in ('Clientes','Reservas','Pós-venda','Documentos','Financeiro','Funil','Dashboard'))):abort(403)
 elif e=='post_pdf':require_permission('Arquivos:enviar','Pós-venda:ver')
 elif e=='read_saved_attachment':
  require_permission('Voucher:importar')
  if not can_any('Clientes:ver','Reservas:ver','Pós-venda:ver'):abort(403)
 elif e in ('funnel_voucher','funnel_voucher_status'):
  require_permission('Voucher:importar','Arquivos:enviar','Funil:fechar')
  if e=='funnel_voucher' and request.method=='POST':require_voucher_context({'id':request.form.get('id',type=int)})
 elif e=='booking_pdf':
  require_permission('Voucher:importar')
  if request.method=='GET' or not request.form.get('confirm'):
   require_permission('Arquivos:enviar')
   if request.form.get('from_reservas')=='1':require_permission('Reservas:criar')
   else:require_permission('Importar reserva PDF:ver')
 elif e=='sales_refresh':
  view=request.args.get('view','')
  require_permission({'dashboard':'Dashboard:ver','ranking':'Ranking de vendas:ver'}.get(view,'invalid:ver'))
 elif e in ('birthday_profile','birthday_gift'):require_permission('Aniversários:editar')
 elif e=='wa_confirm':require_permission('WhatsApp:enviar')
 else:abort(403)
app.jinja_env.globals.update(can=can,can_any=can_any)

@contextmanager
def db():
 with psycopg.connect(DB, row_factory=dict_row, prepare_threshold=None) as c:
  yield c
def hashpw(p,s):return hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(s),600000).hex()
with db() as c:
 c.execute('CREATE TABLE IF NOT EXISTS users (name TEXT PRIMARY KEY,salt TEXT,pw TEXT,role TEXT)'); c.execute('CREATE TABLE IF NOT EXISTS records(id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,module TEXT,data TEXT,owner TEXT)')
 c.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS permissions TEXT')
 if not c.execute('SELECT 1 FROM users').fetchone():
  p=os.environ.get('ADMIN_PASSWORD');
  if not p or len(p)<12: raise RuntimeError('Defina ADMIN_PASSWORD com pelo menos 12 caracteres')
  s=secrets.token_hex(16);c.execute('INSERT INTO users (name,salt,pw,role) VALUES(%s,%s,%s,%s)',('admin',s,hashpw(p,s),'admin'))
@app.before_request
def guard():
 if 'csrf' not in session:session['csrf']=secrets.token_hex(24)
 if request.method=='POST' and not hmac.compare_digest(request.form.get('csrf',''),session['csrf']):
  if request.endpoint=='login':
   app.logger.warning('Login: sessão ou token CSRF inválido')
   return redirect(url_for('login',expired='1'),code=303)
  abort(403)
 if request.endpoint in ('health','captacao','login'):return None
 if session.get('user'):
  with db() as c: active=c.execute('SELECT role,permissions FROM users WHERE name=%s',(session['user'],)).fetchone()
  if not active: session.clear(); return redirect('/login')
  session['role']=active['role'];session['permissions']=active.get('permissions')
  if active['role']=='commercial':
   read_allowed=request.method in ('GET','HEAD') and request.endpoint in COMMERCIAL_READ_ENDPOINTS
   upload_allowed=request.method=='POST' and request.endpoint in COMMERCIAL_WRITE_ENDPOINTS and (request.endpoint!='booking_pdf' or request.form.get('confirm')=='1')
   if not (read_allowed or upload_allowed):abort(403)
  if active['role'] not in ('admin','agent','commercial'):abort(403)
  enforce_permissions()
 if request.endpoint!='login' and not session.get('user'):return redirect('/login')
BASE='''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Clube Turismo CRM</title><style>body{margin:0;font:15px system-ui;background:#f1f5fa;color:#18334f}header{background:#0753a1;color:white;padding:20px;font-size:22px;font-weight:bold}header span{color:#ffdc43}nav{display:flex;flex-wrap:wrap;gap:8px;background:#12375d;padding:12px}nav a{color:white;text-decoration:none;padding:6px}main{max-width:1100px;margin:auto;padding:20px}article,form{background:white;padding:18px;border-radius:10px;margin:12px 0}input,select,textarea{box-sizing:border-box;width:100%;padding:10px;border:1px solid #b8c8da;border-radius:5px;margin:5px 0 12px}button,.btn{background:#0753a1;color:white;border:0;padding:10px 16px;border-radius:6px;text-decoration:none;cursor:pointer}small{color:#52677d}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}.grid article{margin:0}h2{margin-top:0}a{color:#0753a1}pre{white-space:pre-wrap}body{background:#eef4f9;font:15px system-ui;color:#17334e}header{min-height:155px;display:flex;align-items:center;gap:12px;padding:24px clamp(20px,5vw,80px);box-sizing:border-box;font-size:clamp(23px,4vw,36px);background:linear-gradient(90deg,#082d54e8,#0753a14d),url(data:image/jpeg;base64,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) center 55%/cover}header span{font-size:.55em;letter-spacing:2px}nav{background:#12375d;padding:12px clamp(12px,4vw,60px);gap:5px}nav a{border-radius:8px;padding:9px 12px;transition:background .15s}nav a:hover,nav a:focus-visible{background:#ffffff25}main{max-width:1280px;padding:clamp(12px,3vw,32px)}article,form{border:1px solid #dce6ef;border-radius:16px;padding:22px;box-shadow:0 5px 20px #1637590b}input,select,textarea{border-radius:10px;padding:12px;background:#f9fbfd}input:focus,select:focus,textarea:focus{outline:2px solid #3985bf;outline-offset:1px}button,.btn{border-radius:10px;padding:12px 18px;font-weight:650;display:inline-block}button:hover,.btn:hover{background:#12375d}label{font-weight:600}.grid{gap:16px}.grid article{border-top:4px solid #ffcf32}.wa-hero{background:linear-gradient(110deg,#0753a1,#087f83);color:white;padding:25px;border-radius:16px;margin-bottom:20px}.wa-hero h2{margin:0 0 8px}.wa-hero p{margin:0;line-height:1.5}.wa-open{background:#087b51}@media(max-width:600px){header{min-height:125px;flex-wrap:wrap}nav{gap:2px}nav a{font-size:13px;padding:7px}article,form{padding:15px}main{overflow-wrap:anywhere}}
:root{--blue:#0753a1;--ink:#18334f;--yellow:#ffda42;--surface:#fff;--line:#e0e8f2;--muted:#536980}*{box-sizing:border-box}body{background:linear-gradient(135deg,#eef5ff,#f8fafc 65%,#fff9e5);font:15px/1.55 system-ui,sans-serif;color:var(--ink);min-height:100vh}body:has(nav){padding-left:244px}header{min-height:108px;padding:24px 32px;font-size:28px;letter-spacing:-.6px;border-radius:0 0 24px 24px;margin:0 24px;box-shadow:0 8px 28px #12375d19}nav{position:fixed;inset:0 auto 0 0;width:244px;display:flex;flex-direction:column;flex-wrap:nowrap;overflow-y:auto;gap:4px;padding:18px 12px;background:#fff;border-right:1px solid var(--line);z-index:10}nav:before{content:'CLUBE TURISMO  /  CRM';font-size:13px;font-weight:800;color:var(--blue);padding:12px 10px 20px;letter-spacing:.5px}nav a{display:flex;align-items:center;gap:10px;color:var(--ink);padding:10px 13px;border-radius:12px;font-weight:600;font-size:14px;text-decoration:none}nav a:before{content:'◇';color:var(--blue);font-size:17px}nav a:hover,nav a[aria-current=page]{background:#e8f1ff;color:var(--blue)}nav a[aria-current=page]{box-shadow:inset 4px 0 var(--yellow)}nav a:last-child{margin-top:auto;color:#a12d39}main{max-width:1500px;padding:24px 32px;margin:auto;min-width:0}article,form{background:var(--surface);border:1px solid var(--line);border-radius:20px;padding:22px;box-shadow:0 5px 22px #18334f09;margin:14px 0}article form{box-shadow:none;border:0;padding:12px 0;margin:8px 0}h1,h2,h3{letter-spacing:-.55px;line-height:1.25}h2{font-size:clamp(20px,2.2vw,28px)}input,select,textarea{font:inherit;border:1px solid #ccd8e6;border-radius:12px;background:#f8faff;padding:11px 13px;color:var(--ink)}input[type=checkbox],input[type=radio]{width:auto}input[type=file]{max-width:100%;background:#edf5ff;border:1px dashed #8caed1}button,.btn{font:inherit;font-weight:700;border-radius:12px;padding:11px 17px;background:var(--blue);box-shadow:0 3px 8px #0753a119;transition:background .15s,transform .15s}button:hover,.btn:hover{background:#12375d;transform:translateY(-1px)}a:focus-visible,button:focus-visible{outline:3px solid #e1b600;outline-offset:3px}.grid{gap:18px;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr))}.grid article{border-top:4px solid var(--yellow)}.worldhero form{background:#fff;color:var(--ink)}.worldhero small{color:#fff}.worldhero img[hidden]{display:none}.worldgrid div{border:1px solid #ffffff35}.dashhead,.wa-hero,.worldhero{border-radius:24px;box-shadow:0 8px 24px #0753a120}pre{overflow:auto}img{max-width:100%}@media(max-width:850px){body:has(nav){padding-left:0}header{margin:0;border-radius:0;min-height:90px;padding:18px}nav{position:sticky;top:0;width:100%;flex-direction:row;overflow-x:auto;overflow-y:hidden;border-right:0;border-bottom:1px solid var(--line);padding:8px;gap:5px}nav:before{display:none}nav a{white-space:nowrap;padding:9px 12px}nav a:last-child{margin-top:0}main{padding:16px}article,form{padding:16px}}@media(prefers-reduced-motion:reduce){*{transition:none!important}}

.modulehero{display:flex;justify-content:space-between;align-items:center;gap:18px;background:linear-gradient(115deg,#0753a1,#3979bd);color:white;padding:26px;border-radius:24px;margin-bottom:20px}.modulehero h2{color:white;margin:4px 0;font-size:30px}.modulehero p{margin:0;color:white}.modulehero .btn{background:#ffda42;color:#18334f}.searchbar{display:flex;gap:12px;align-items:center}.searchbar input{flex:1;margin:0}.editor{background:white;border:1px solid #e0e8f2;border-radius:20px;padding:18px;margin:18px 0}.editor summary{cursor:pointer;font-weight:700;color:#0753a1}.fieldgrid,.recordgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:16px}.recordcard{min-width:0;overflow-wrap:anywhere}.recordtitle,.recordactions{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.recordtitle h3{margin:0}.avatar{display:grid;place-items:center;background:#e1edff;color:#0753a1;border-radius:50%;width:48px;height:48px;font-weight:800;text-transform:uppercase}.recordcard dl{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:8px;font-size:13px}.recordcard dt{color:#536980}.recordcard dd{margin:0}.recordactions form{margin:0;padding:0;box-shadow:none;border:0;background:transparent}.recordactions form button{background:#fff0ef;color:#9c3028}.recordactions .btn{margin:0}@media(max-width:600px){.modulehero{flex-direction:column;align-items:flex-start}.searchbar{flex-wrap:wrap}}
.bookingdetail{background:#f4f8ff;border:1px solid #dbe7f5;border-radius:18px;padding:18px;margin:16px 0;min-width:0}.bookingdetail h3{color:#0753a1;margin-top:16px}.bookingvalue{background:white;border:1px solid #dbe7f5;border-radius:10px;padding:10px;margin:5px 0;overflow-wrap:anywhere}.bookingdetail label{color:#0753a1;font-weight:600}.bookingdetail .fieldgrid{grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr))}</style><header>Clube Turismo <span>✈ CRM PRO</span></header>{% if session.user %}<nav>{% for m in menu %}<a href="/?m={{m|urlencode}}" {% if request.endpoint == 'home' and request.args.get('m','Dashboard') == m %}aria-current="page"{% endif %}>{{m}}</a>{% endfor %}<a href="/logout">Sair</a></nav>{% endif %}<main>'''
END='</main></html>'
HIDDEN_MODULES = {"Cotações", "Pacotes", "Agenda", "Fornecedores"}

def page(body,**kw):
 kw.setdefault('service_categories',SERVICE_CATEGORIES)
 kw.setdefault('service_extra_fields',SERVICE_EXTRA_FIELDS)
 kw.setdefault('hotel_detail_fields',HOTEL_DETAIL_FIELDS)
 if isinstance(kw.get('preview'),dict):kw['preview']=normalize_booking_details(kw['preview'])
 kw.setdefault('flight_detail_fields',FLIGHT_DETAIL_FIELDS)
 kw.setdefault('passenger_fields',PASSENGER_FIELDS)
 kw.setdefault('passenger_visible_fields',PASSENGER_VISIBLE_FIELDS)
 kw.setdefault('passenger_profile_fields',[key for key,_,_ in PASSENGER_PERSONAL_FIELDS if key!='Nome'])
 if request.endpoint=='home' and request.args.get('m','Dashboard') in ('Reservas','Pós-venda','Documentos','Financeiro','Dashboard','Cotações','Funil'):
  if session.get('role')!='commercial':body+=SHARED_FILES
  kw.update(shared_context())
 return render_template_string(BASE+CLIENT_CARD_CSS+GLOBAL_GALLERY_CSS+body+END,menu=visible_menu(),**kw)
@app.errorhandler(403)
def forbidden_permission(error):
 return '<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Acesso não autorizado | Clube Turismo</title><body style="font:16px system-ui;background:#edf3fa;color:#18334f;padding:35px"><main style="max-width:600px;margin:auto;background:white;border-radius:18px;padding:30px"><h2>Acesso não autorizado</h2><p>Seu perfil ou suas permissões não permitem esta função. Solicite a liberação ao administrador.</p><a href="/" style="color:#0753a1">Voltar ao CRM</a> · <a href="/logout">Sair</a></main></body></html>',403

@app.get('/health')
def health():return 'ok'
@app.route('/login',methods=['GET','POST'])
def login():
 if request.method=='GET' and session.get('user'):
  session.clear();session['csrf']=secrets.token_hex(24)
 err='Sessão expirada. Digite novamente seu usuário e senha. Se persistir, habilite os cookies do navegador.' if request.args.get('expired')=='1' else ''
 if request.method=='POST':
  with db() as c:u=c.execute('SELECT * FROM users WHERE name=%s',(request.form.get('name','').strip(),)).fetchone()
  if u and hmac.compare_digest(u['pw'],hashpw(request.form.get('password',''),u['salt'])):
   session.clear();session.update(user=u['name'],role=u['role']);return redirect('/')
  err='Usuário ou senha inválidos. Confira o login cadastrado com o administrador.'
 return render_template_string('''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Login | Clube Turismo</title><style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#edf3fa;font:16px system-ui;color:#12375d}main{width:min(360px,85vw);background:white;padding:28px;border-radius:16px;box-shadow:0 10px 35px #12375d22}header{background:#0753a1;color:white;padding:20px;border-radius:10px;text-align:center;font-size:24px;font-weight:bold}small{display:block;color:#ffdc43;font-size:14px}label{display:block;margin-top:16px}input,button{box-sizing:border-box;width:100%;padding:12px;margin-top:6px;border:1px solid #bbc9da;border-radius:8px;font:inherit}button{background:#0753a1;color:white;border:0;margin-top:20px;cursor:pointer}p{color:#a22}body{background:linear-gradient(135deg,#e7f1ff,#fff9e5);font-family:system-ui,sans-serif}main{box-sizing:border-box;border-radius:24px;max-width:95vw}header{border-radius:18px;background:linear-gradient(120deg,#0753a1,#12375d)}input,select,button,.btn{border-radius:12px}button,.btn{font-weight:700}article,form{border-radius:20px}</style><main><header>Clube Turismo<small>CRM • Gestão de vendas</small></header><h2>Acesse sua conta</h2><form method="post" action="/login"><input type="hidden" name="csrf" value="{{session.csrf}}"><label for="name">Usuário</label><input id="name" name="name" autocomplete="username" required><label for="password">Senha</label><input id="password" type="password" name="password" autocomplete="current-password" required><button>Entrar</button><p role="alert">{{err}}</p></form></main></html>''',err=err)
@app.after_request
def no_private_cache(response):
 if request.endpoint not in ('health','captacao'):
  response.headers['Cache-Control']='no-store, private'
 return response

@app.route('/logout')
def logout():session.clear();return redirect('/login')
@app.route('/')
def home():
 m=request.args.get('m','Dashboard');q=request.args.get('q','').lower(); edit=request.args.get('edit',type=int)
 if not request.args.get('m') and not can(m+':ver'):
  items=visible_menu()
  if items:return redirect(url_for('home',m=items[0]))
  return page('<article><h2>Acesso ao CRM</h2><p>Nenhuma função foi liberada para este usuário. Solicite a autorização ao administrador.</p></article>')

 if session.get('role')=='commercial':
  if m=='Dashboard':abort(403)
  if m not in COMMERCIAL_MENU:abort(403)
  if ('edit' in request.args and m not in COMMERCIAL_EDIT_FIELDS) or ('new' in request.args and m not in COMMERCIAL_CREATE_MODULES) or ('review' in request.args and (m!='Reservas' or not request.args.get('record',type=int))):abort(403)
  if m=='Clientes':return client_gallery()
  if m=='Carteira de clientes':return carteira_page()
  if m=='Ranking de vendas':return ranking_page()
  allowed=['Clientes','Histórico aniversário'] if m=='Aniversários' else list(COMMERCIAL_MODULES)
  with db() as c:
   rows=c.execute("SELECT id,module,owner,data FROM records WHERE module=ANY(%s) ORDER BY id DESC",(allowed,)).fetchall()
  records=[dict(id=r['id'],module=r['module'],data=json.loads(r['data']),owner=r['owner']) for r in rows]
  if m=='Aniversários':return birthday_page(records)
  if m=='Funil' and not (edit is not None or request.args.get('new')=='1'):return funnel_board(records)
  return record_gallery(m,records)
 if m=='Clientes':return client_gallery()
 if m=='Revisar duplicidades':return duplicate_review()
 if m=='Backup do Sistema':return backup_page()
 if m=='Atualizar cadastros':return redirect(url_for('historic_voucher_page'))
 if m=='Carteira de clientes':return carteira_page()
 if m=='Ranking de vendas':return ranking_page()
 if m=='Vendedores':return team_page()
 with db() as c: rows=c.execute("SELECT * FROM records WHERE module NOT IN (%s,%s) ORDER BY id DESC", ('PDF pós-venda','PDF importação temporária')).fetchall()
 records=[dict(id=r['id'],module=r['module'],data=json.loads(r['data']),owner=r['owner']) for r in rows if session['role']=='admin' or r['owner']==session['user']]
 if m in HIDDEN_MODULES:return redirect('/')
 if m=='Importar reserva PDF':return redirect('/importar-reserva-pdf')
 if m=='Aniversários':return birthday_page(records)
 if m=='Central de leads':return lead_dashboard(records)
 if m=='Funil' and not (edit is not None or request.args.get('new')=='1'):return funnel_board(records)
 if m in modules:return record_gallery(m,records)
 if m=='WhatsApp':return whatsapp_marketing(records)
 if m=='IA':return page('''<h2>Assistente comercial</h2><article><p>Gerador local de texto por modelo (não é IA generativa).</p><input id="d" placeholder="Destino"><input id="v" placeholder="Valor total" type="number"><button onclick="document.getElementById('o').value='✈️ CLUBE TURISMO – '+document.getElementById('d').value+'\\nValor total: R$ '+document.getElementById('v').value+'\\nConsulte disponibilidade e condições.'">Gerar promoção</button><textarea id="o" rows="6"></textarea></article>''')
 if m=='Configurações':
  return page('''<h2>Configurações</h2>{% if session.role=='admin' %}<article><a class="btn" href="/?m=Vendedores">Gerenciar vendedores</a> <a class="btn" href="/?m=Backup+do+Sistema">Backup do Sistema</a> <a class="btn" href="/?m=Carteira+de+clientes">Carteira de clientes</a></article>{% endif %}<article>Gmail, Google Agenda, API WhatsApp e IA generativa: configuração externa pendente.</article>''')
 if m=='Importar arquivos':
  if session['role']!='admin':abort(403)
  return page('''<h2>Importar arquivos</h2>{% for msg in get_flashed_messages() %}<article role="status">{{msg}}</article>{% endfor %}<form method="post" action="/import-records" enctype="multipart/form-data"><input type="hidden" name="csrf" value="{{session.csrf}}"><label>Módulo de destino</label><select name="module" id="mod">{% for k in mods %}<option>{{k}}</option>{% endfor %}</select><p><a href="/import-model?module=Clientes" onclick="this.href='/import-model?module='+encodeURIComponent(document.getElementById('mod').value)">Baixar modelo CSV (abre no Excel)</a></p><label>Arquivo CSV, XLSX ou JSON</label><input type="file" name="file" accept=".csv,.xlsx,.json" required><p>Até 1 MB e 2.000 registros. Use os cabeçalhos do modelo; Excel: primeira aba; JSON: lista de objetos. Telefones devem estar em formato texto.</p><button>Validar e importar</button></form>''',mods=modules)
 if m=='Dashboard':return dashboard(records)
 counts={k:sum(r['module']==k for r in records) for k in modules};return page('<h2>{{m}}</h2><div class="grid">{% for k,v in counts.items() %}<article><small>{{k}}</small><h2>{{v}}</h2></article>{% endfor %}</div>{% if session.role=="admin" %}<p><a class="btn" href="/?m=Backup+do+Sistema">Backup do Sistema</a></p>{% endif %}',m=m,counts=counts)
def dashboard(records):
 from collections import Counter
 report=sales_report('dashboard')
 owner=report['owner']
 rr=[r for r in records if not owner or r['owner']==owner]
 counts=Counter(r['module'] for r in rr);funnel=Counter(str(r['data'].get('Etapa') or 'Sem etapa') for r in rr if r['module']=='Funil')
 # Upcoming trips include only records the user can open; no cross-wallet customer details.
 today=datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()
 access_sales=[r for r in records if r['module']=='Reservas' and confirmed_sale(r['data']) and (not owner or sale_credit(r)==owner) and sale_matches_filter(r['data'],report)]
 trips=sorted([(str(r['data'].get('Ida','')),r['data'].get('Cliente',''),r['data'].get('Destino','')) for r in access_sales if str(r['data'].get('Ida',''))>=today])[:8]
 return page(WORLD+birthday_panel(records)+DASHBOARD,**report,counts=counts,funnel=funnel,trips=trips)

DASHBOARD_SALES='''<p class="sales-filter-label">Período: {{filter_label}}</p>{% if filter_error %}<article role="alert">{{filter_error}}</article>{% endif %}<div class="cg-subcard"><strong>{{reservations_count}} reserva(s) cadastrada(s) no filtro</strong> · {{agency_quantity}} venda(s) confirmada(s) · {{pending_count}} a conferir · {{cancelled_count}} cancelada(s).{% if missing_amount %}<p>{{missing_amount}} venda(s) sem valor positivo cadastrado. Confira o campo Valor na reserva.</p>{% endif %}{% if undated_total %}<p>{{undated_total}} venda(s) sem data de fechamento registrada; aparecem somente em Todos os períodos. Preencha a Data da venda na reserva para filtrá-las no calendário.</p>{% endif %}{% if pending_count and session.role in ('admin','agent') %}<p><a class="cg-outline" href="{{url_for('home',m='Reservas')}}">Conferir reservas</a></p>{% endif %}</div><div class="grid">{% for label,value in [('Vendas confirmadas',agency_quantity),('Valor das vendas',agency_total),('Ticket médio',agency_ticket),('Vendas da equipe',total)] %}<article class="kpi"><small>{{label}}</small><h2>{{value}}</h2></article>{% endfor %}</div>
{% if outside %}<p class="cg-note">{{outside}} venda(s) sem vendedor ativo: {{outside_value}}. Incluídas no total geral, fora do ranking.</p>{% endif %}
<div class="dashcharts">{% for title,items in charts %}<article><h3>{{title}}</h3>{% for name,value,pct in items %}<div class="barlabel"><span>{{name}}</span><b>{{value}}</b></div><div class="bartrack"><div class="barfill" style="width:{{pct}}%"></div></div>{% else %}<p>Sem vendas para o filtro selecionado.</p>{% endfor %}</article>{% endfor %}</div>'''
SALES_AUTO_REFRESH='''<script>(()=>{const live=document.getElementById('live-sales'),status=document.getElementById('sales-refresh-status');if(!live||!status)return;let busy=false,last=Date.now();async function refresh(){if(busy||document.hidden)return;busy=true;try{const r=await fetch(live.dataset.refresh,{credentials:'same-origin',cache:'no-store'});if(!r.ok||r.redirected||r.headers.get('X-CRM-Sales-Fragment')!=='1')throw Error('refresh');const html=await r.text();live.innerHTML=html;last=Date.now();status.textContent='Vendas sincronizadas às '+new Date().toLocaleTimeString('pt-BR')+' • atualização a cada 60 segundos.';}catch(e){status.textContent='Atualização automática indisponível no momento. Tentando novamente em até 60 segundos.';}finally{busy=false;}}setInterval(refresh,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden&&Date.now()-last>5000)refresh();});})();</script>'''
SALES_CALENDAR_FIELDS='''<fieldset class="sale-calendar"><legend>Data da venda</legend><label>Consultar por<select name="filter_mode" data-filter-mode><option value="all" {{'selected' if filter_mode=='all' else ''}}>Todos os períodos</option><option value="day" {{'selected' if filter_mode=='day' else ''}}>Dia</option><option value="month" {{'selected' if filter_mode=='month' else ''}}>Mês</option><option value="range" {{'selected' if filter_mode=='range' else ''}}>Intervalo de datas</option></select></label><label data-date-mode="day">Dia da venda<input type="date" name="sale_day" value="{{sale_day}}"></label><label data-date-mode="month">Mês da venda<input type="month" name="period" value="{{period}}"></label><label data-date-mode="range">De<input type="date" name="range_start" value="{{range_start}}"></label><label data-date-mode="range">Até<input type="date" name="range_end" value="{{range_end}}"></label></fieldset>'''
SALES_CALENDAR_STYLE='''<style>.sale-calendar{border:0;padding:0;margin:0;flex:2;display:flex;gap:10px;align-items:flex-end;flex-wrap:wrap;min-width:0}.sale-calendar legend{font-size:13px;font-weight:700;margin-bottom:5px;color:#34516f}.sale-calendar label{flex:1;min-width:140px;margin:0}.sale-calendar select,.sale-calendar input{margin:5px 0 0;min-height:42px}.sale-calendar label[hidden]{display:none!important}.sales-date-filter{align-items:flex-end;flex-wrap:wrap}.sales-date-filter>label{flex:1;min-width:150px;margin:0}.sales-date-filter>button{align-self:flex-end;white-space:nowrap}.sales-date-filter>a{align-self:center}.sales-filter-label{font-size:13px;color:#34516f;margin:8px 0;font-weight:700}@media(max-width:600px){.sale-calendar{flex-basis:100%}.sale-calendar label{min-width:120px}.sales-date-filter>label{flex-basis:100%}}</style>'''
SALES_CALENDAR_SCRIPT='''<script>(()=>{for(const form of document.querySelectorAll('.sales-date-filter')){const mode=form.querySelector('[data-filter-mode]');if(!mode)continue;const fields=[...form.querySelectorAll('[data-date-mode]')];function adapt(){for(const label of fields){const active=label.dataset.dateMode===mode.value;label.hidden=!active;const input=label.querySelector('input');input.disabled=!active;input.required=active;}const start=form.querySelector('[name=range_start]'),end=form.querySelector('[name=range_end]');end.min=mode.value==='range'?start.value||'':'';}mode.addEventListener('change',adapt);form.querySelector('[name=range_start]').addEventListener('change',adapt);adapt();}})();</script>'''
DASHBOARD='''<style>
.dashhead{background:linear-gradient(110deg,#0753a1,#12375d);color:white;padding:24px;border-radius:12px}.dashhead h2{margin:0}.dashhead p{margin-bottom:0}.kpi{border-top:4px solid #ffcf32;box-shadow:0 3px 12px #18334f12}.kpi h2{font-size:clamp(20px,3vw,30px);margin:8px 0}.dashcharts{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:14px}.dashcharts article{margin:0}.bartrack{background:#e8eff7;border-radius:5px;height:14px;overflow:hidden;margin:5px 0 13px}.barfill{background:linear-gradient(90deg,#0753a1,#2588cc);height:100%;border-radius:5px}.barlabel{display:flex;justify-content:space-between;gap:10px;font-size:13px}.filters{display:flex;flex-wrap:wrap;gap:12px;align-items:end}.filters label{flex:1;min-width:150px}.filters select{margin-bottom:0}.trip{padding:10px 0;border-bottom:1px solid #e8eff7}.modulelink{text-decoration:none;display:block}.modulelink b{font-size:23px;display:block}</style>
<div class="dashhead"><h2>Dashboard comercial</h2><p>Clube Turismo • Indicadores da agência</p></div>
<form class="filters sales-date-filter" method="get"><input type="hidden" name="m" value="Dashboard"><label>Responsável<select name="owner"><option value="">Todos</option>{% for o in owners %}<option {% if o==owner %}selected{% endif %}>{{o}}</option>{% endfor %}</select></label>'''+SALES_CALENDAR_FIELDS+'''<button>Filtrar</button><a href="/">Limpar</a></form>
<section id="live-sales" data-refresh="{{url_for('sales_refresh',view='dashboard',owner=owner,filter_mode=filter_mode,sale_day=sale_day,period=period,range_start=range_start,range_end=range_end)}}">'''+DASHBOARD_SALES+'''</section>
<p class="cg-note" id="sales-refresh-status">Indicadores de vendas atualizados automaticamente a cada 60 segundos.</p>
<p><small>O filtro de vendas considera o vendedor que realizou a venda. Clientes e funil consideram a carteira atual.</small></p>
<div class="dashcharts"><article><small>Clientes cadastrados na carteira</small><h2>{{counts.get('Clientes',0)}}</h2></article><article><h3>Funil de vendas</h3>{% for name,n in funnel.items() %}<div class="barlabel"><span>{{name}}</span><b>{{n}}</b></div><div class="bartrack"><div class="barfill" style="width:{{100*n/(funnel.values()|sum)}}%"></div></div>{% else %}<p>Sem negociações no funil.</p>{% endfor %}</article></div>
<article><h3>Próximos embarques</h3>{% for day,client,dest in trips %}<div class="trip"><b>{{day}}</b> — {{client}} • {{dest}}</div>{% else %}<p>Nenhum embarque no filtro.</p>{% endfor %}</article><h3>Acesso rápido</h3><div class="grid">{% for k in ['Clientes','Funil','Reservas','Financeiro','Metas','Pós-venda','Documentos'] %}<article><a class="modulelink" href="/?m={{k|urlencode}}">{{k}}<b>{{counts.get(k,0)}}</b></a></article>{% endfor %}</div>{% if session.role=='admin' %}<p><a class="btn" href="/export">Exportar dados JSON</a></p>{% endif %}'''+SALES_CALENDAR_STYLE+SALES_CALENDAR_SCRIPT+SALES_AUTO_REFRESH


SHARED_FILES = """<details class="cg-subcard cg-attachment-section"><summary>Arquivos integrados</summary><p>Envie uma vez e consulte nas abas relacionadas. Selecione o cliente e, se houver, a reserva.</p>{% for msg in get_flashed_messages() %}<p>{{msg}}</p>{% endfor %}{% if can is not defined or (can('Arquivos:enviar')) %}<form method="post" action="/arquivos-integrados" enctype="multipart/form-data"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="return_module" value="{{shared_module}}"><input type="hidden" name="return_edit" value="{{shared_edit or ''}}"><label>Cliente</label><select name="client" required><option value="">Selecione</option>{% for c in shared_clients %}<option value="{{c.id}}" {% if shared_selected==c.id %}selected{% endif %}>{{c.label}} (#{{c.id}})</option>{% endfor %}</select><label>Reserva (opcional)</label><select name="reservation"><option value="">Sem reserva</option>{% for c in shared_reservations %}<option value="{{c.id}}" {% if shared_module=='Reservas' and shared_edit==c.id %}selected{% endif %}>{{c.label}} (#{{c.id}})</option>{% endfor %}</select><input type="file" name="files" multiple required><small>Até 5 arquivos de 5 MB cada. PDF, imagens, documentos e planilhas.</small><button>Enviar e vincular</button></form>{% endif %}<h3>Documentos disponíveis ({{shared_docs|length}})</h3>{% for d in shared_docs %}<p><b>{{d.client_label}}</b> · {{d.name}} {% if d.reservation %}· Reserva #{{d.reservation}}{% endif %} {% if can is not defined or can('Arquivos:baixar') %}<a href="/arquivos-integrados/{{d.id}}">Baixar</a>{% endif %}</p>{% else %}<p>Nenhum documento vinculado neste filtro.</p>{% endfor %}</details>"""

def linked_client(data, owner, clients):
 explicit=data.get('client') or data.get('ID cliente CRM')
 if explicit:
  return next((k for k,r in clients.items() if str(k)==str(explicit) and r['owner']==owner),None)
 original=str(data.get('ID cliente original') or '').strip()
 name=str(data.get('Cliente') or '').strip().casefold()
 matches=[]
 for k,r in clients.items():
  if r['owner']!=owner:continue
  d=json.loads(r['data'])
  if original:
   match=str(d.get('ID original') or '').strip()==original
  else:match=bool(name) and str(d.get('Nome') or '').strip().casefold()==name
  if match:matches.append(k)
 return matches[0] if len(matches)==1 else None

def shared_context():
 m=request.args.get('m','Dashboard');edit=request.args.get('edit',type=int) or request.args.get('record',type=int)
 role=session.get('role');actor=session.get('user')
 with db() as c:
  allowed=list(COMMERCIAL_MODULES) if role=='commercial' else ['Clientes','Reservas','Pós-venda','Documentos','Financeiro','Cotações','Funil']
  rows=c.execute("SELECT id,module,owner,data FROM records WHERE module=ANY(%s) AND (%s OR owner=%s)",(allowed,role in ('admin','commercial'),actor)).fetchall()
  docs=c.execute("SELECT id,owner,data::jsonb - 'content' AS meta FROM records WHERE module='PDF pós-venda' AND (%s OR owner=%s)",(role in ('admin','commercial'),actor)).fetchall()
 clients={r['id']:r for r in rows if r['module']=='Clientes'}
 reservations={r['id']:r for r in rows if r['module']=='Reservas'}
 byid={r['id']:r for r in rows};data={r['id']:json.loads(r['data']) for r in rows}
 from collections import defaultdict
 names=defaultdict(list);originals=defaultdict(list)
 for i,r in clients.items():
  d=data[i];n=str(d.get('Nome') or '').strip().casefold();o=str(d.get('ID original') or '').strip()
  if n:names[r['owner'],n].append(i)
  if o:originals[r['owner'],o].append(i)
 def client_for(r):
  if r['module']=='Clientes':return r['id']
  d=data[r['id']];owner=r['owner'];explicit=d.get('client') or d.get('ID cliente CRM')
  if explicit:
   i=crm_record_id(explicit);return i if i in clients and clients[i]['owner']==owner else None
  original=str(d.get('ID cliente original') or '').strip();name=str(d.get('Cliente') or '').strip().casefold()
  matches=originals[owner,original] if original else names[owner,name] if name else []
  return matches[0] if len(matches)==1 else None
 client_ids={i:client_for(r) for i,r in byid.items()};refs=defaultdict(list)
 for i,r in reservations.items():
  ref=str(data[i].get('Localizador') or '').strip().casefold()
  if ref and client_ids[i]:refs[r['owner'],client_ids[i],ref].append(i)
 def reservation_for(r):
  i=r['id'];d=data[i]
  if r['module']=='Reservas':return i
  rid=crm_record_id(d.get('ID reserva CRM'))
  if rid:return rid if rid in reservations and reservations[rid]['owner']==r['owner'] and client_ids[rid]==client_ids[i] else None
  ref=str(d.get('Localizador') or d.get('Referência') or '').strip().casefold()
  if not ref and r['module']=='Financeiro' and str(d.get('Descrição') or '').startswith('Reserva ') and ' — ' in str(d.get('Descrição')):
   ref=str(d['Descrição']).split(' — ',1)[0][len('Reserva '):].strip().casefold()
  matches=refs[r['owner'],client_ids[i],ref]
  return matches[0] if len(matches)==1 else None
 reservation_ids={i:reservation_for(r) for i,r in byid.items()}
 def label(r):return data[r['id']].get('Nome') or data[r['id']].get('Cliente') or 'Sem nome'
 all_docs=[];by_client=defaultdict(list);by_attachment={}
 for row in docs:
  d=row['meta'];parent=crm_record_id(d.get('parent'));cid=crm_record_id(d.get('client'))
  if not cid and parent in byid:cid=client_ids[parent]
  if cid not in clients or clients[cid]['owner']!=row['owner']:continue
  rid=crm_record_id(d.get('reservation'))
  if not rid and parent in byid and client_ids[parent]==cid:rid=reservation_ids[parent]
  # A document explicitly linked to a different reservation is not treated as a client-wide file.
  if rid and (rid not in reservations or client_ids[rid]!=cid or reservations[rid]['owner']!=row['owner']):continue
  item=dict(id=row['id'],name=d.get('name') or 'Documento',client_id=cid,client_label=label(clients[cid]),reservation=rid,parent=parent,legacy=False,readable=os.path.splitext(str(d.get('name') or '').lower())[1] in BOOKING_READ_EXTENSIONS)
  all_docs.append(item);by_client[cid].append(item);by_attachment[item['id']]=item
 def for_record(i):
  r=byid.get(i)
  if not r:return []
  d=data[i];cid=client_ids[i];rid=reservation_ids[i]
  if r['module']=='Documentos' and crm_record_id(d.get('ID arquivo CRM')):
   item=by_attachment.get(crm_record_id(d['ID arquivo CRM']))
   return [item] if item and item['client_id']==cid else []
  result=[]
  for item in by_client.get(cid,[]):
   if item['parent']==i:result.append(item);continue
   if item['parent'] in byid and not item['reservation'] and byid[item['parent']]['module']=='Pós-venda' and r['module'] in ('Reservas','Pós-venda'):continue
   if not rid or not item['reservation'] or item['reservation']==rid:result.append(item)
  return result
 current=byid.get(edit);selected=client_ids.get(edit) if current else None
 out=for_record(edit) if current and selected else all_docs
 visible_ids=[i for i,r in byid.items() if r['module']==m]
 # Links are derived from the same attachment record on every page, never copied.
 shared_by_record={i:for_record(i) for i in visible_ids}
 return dict(shared_module=m,shared_edit=edit,shared_selected=selected,shared_clients=[dict(id=k,label=label(v)) for k,v in clients.items()],shared_reservations=[dict(id=k,label=label(v)) for k,v in reservations.items() if not selected or client_ids[k]==selected],shared_docs=out,shared_docs_by_record=shared_by_record)

@app.post('/arquivos-integrados')
def shared_upload():
 from werkzeug.utils import secure_filename
 role=session.get('role')
 if role not in ('admin','agent','commercial'):abort(403)
 commercial=role=='commercial'
 cid=request.form.get('client',type=int);rid=request.form.get('reservation',type=int)
 m=request.form.get('return_module','Documentos')
 target=request.form.get('return_edit',type=int)
 if commercial:
  if m not in COMMERCIAL_ATTACHMENT_MODULES:abort(403)
  if not cid or (m=='Clientes' and target!=cid) or (m=='Reservas' and (not rid or target!=rid)) or (m=='Pós-venda' and (not target or rid)):abort(400)
 m=m if m in ('Clientes','Reservas','Pós-venda','Documentos','Financeiro','Dashboard','Cotações','Funil') else 'Documentos'
 def return_to_module():
  if m=='Clientes' and cid:return attachment_return(cid)
  if m=='Reservas' and rid:return redirect(url_for('home',m=m,record=rid))
  if commercial:return redirect(url_for('home',m=m,record=target))
  return redirect(url_for('home',m=m,edit=target))
 files=request.files.getlist('files');payload=[]
 requested_read=request.form.get('auto_booking')=='1'
 reservation_read=m=='Reservas' and requested_read
 post_read=commercial and m=='Pós-venda' and requested_read
 if reservation_read and (not rid or request.form.get('return_edit',type=int)!=rid or len(files)!=1):abort(400)
 if commercial and requested_read and len(files)!=1:
  flash('Para importar um voucher, selecione um arquivo por vez.','error');return return_to_module()
 if not 1<=len(files)<=5:abort(400)
 for f in files:
  name=secure_filename(f.filename or '');raw=f.stream.read(5*1024*1024+1)
  if not name or not raw or len(raw)>5*1024*1024 or name.rsplit('.',1)[-1].lower() not in ('pdf','png','jpg','jpeg','webp','doc','docx','xls','xlsx','csv','txt'):
   flash('Arquivo inválido ou acima de 5 MB.');return return_to_module()
  if (reservation_read or (commercial and requested_read)) and (os.path.splitext(name.lower())[1] not in BOOKING_READ_EXTENSIONS or (name.lower().endswith('.pdf') and b'%PDF-' not in raw[:1024])):
   flash('Selecione um voucher PDF, imagem, DOCX, XLSX, CSV ou TXT válido de até 5 MB.','error');return return_to_module()
  payload.append((name,raw))
 ids=[];added=0
 with db() as c:
  c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
  client=c.execute("SELECT owner,data FROM records WHERE id=%s AND module='Clientes' FOR UPDATE",(cid,)).fetchone()
  if not client or (role=='agent' and client['owner']!=session['user']):abort(404)
  owner=client['owner'];name=json.loads(client['data']).get('Nome') or 'Cliente'
  parent=None;ref=''
  if commercial and m=='Pós-venda':
   # Confirm the exact post-sale record, its original owner and its customer.
   post=c.execute("SELECT owner,data FROM records WHERE id=%s AND module='Pós-venda' FOR UPDATE",(target,)).fetchone()
   owner_clients={x['id']:x for x in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,)).fetchall()}
   if not post or post['owner']!=owner or linked_client(json.loads(post['data']),owner,owner_clients)!=cid:abort(404)
   parent=target
   pdata=json.loads(post['data']);ref=str(pdata.get('Localizador') or '').strip()
   rid=crm_record_id(pdata.get('ID reserva CRM'))
   if pdata.get('ID reserva CRM') and not rid:abort(400)
   if not rid and ref:
    matches=[r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Reservas' AND owner=%s",(owner,)).fetchall() if linked_client(json.loads(r['data']),owner,owner_clients)==cid and str(json.loads(r['data']).get('Localizador') or '').strip().casefold()==ref.casefold()]
    if len(matches)==1:rid=matches[0]['id']
   if post_read and not rid:
    flash('Abra uma reserva vinculada a este pós-venda para importar o voucher.','error');return return_to_module()
  if rid:
   res=c.execute("SELECT owner,data FROM records WHERE id=%s AND module='Reservas'",(rid,)).fetchone()
   owner_clients={x['id']:x for x in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,)).fetchall()}
   if not res or res['owner']!=owner or linked_client(json.loads(res['data']),owner,owner_clients)!=cid:
    flash('A reserva não corresponde ao cliente selecionado.');return return_to_module()
   ref=str(json.loads(res['data']).get('Localizador') or '')
   posts=c.execute("SELECT id,owner,data FROM records WHERE module='Pós-venda' AND owner=%s",(owner,)).fetchall()
   matches=[x for x in posts if linked_client(json.loads(x['data']),owner,owner_clients)==cid and (crm_record_id(json.loads(x['data']).get('ID reserva CRM'))==rid or (ref and not json.loads(x['data']).get('ID reserva CRM') and str(json.loads(x['data']).get('Localizador') or '')==ref))]
   if parent is None and len(matches)==1:parent=matches[0]['id']
  for filename,raw in payload:
   aid,created=store_integrated_attachment(c,owner,cid,name,raw,filename,rid,parent,ref,strict_scope=commercial and (m=='Pós-venda' or bool(rid)))
   ids.append(aid);added+=int(created)
 flash(f'{added} arquivo(s) integrado(s) ao cadastro e às áreas relacionadas; {len(ids)-added} repetido(s) reaproveitado(s).')
 if reservation_read or post_read or (commercial and requested_read and m=='Clientes'):
  return preview_saved_attachment(ids[0],reservation=rid)
 if m=='Clientes' and len(ids)==1 and request.form.get('auto_booking')=='1' and os.path.splitext(payload[0][0].lower())[1] in BOOKING_AUTO_EXTENSIONS:
  return preview_saved_attachment(ids[0],automatic=True)
 return return_to_module()

@app.get('/arquivos-integrados/<int:i>')
def shared_download(i):
 with db() as c:found=authorized_attachment(c,i,session['user'],session['role'])
 if not found:abort(404)
 row,d,client=found
 response=send_file(io.BytesIO(base64.b64decode(d['content'])),mimetype='application/octet-stream',as_attachment=True,download_name=d['name']);response.headers['X-Content-Type-Options']='nosniff';return response

@app.post('/pos-venda/pdf/<int:i>')
def post_pdf(i):
 from werkzeug.utils import secure_filename
 files=request.files.getlist('pdf')
 if not files or len(files)>5: abort(400)
 payload=[]
 for f in files:
  raw=f.stream.read(5*1024*1024+1)
  if not f.filename.lower().endswith('.pdf') or not raw.startswith(b'%PDF-') or len(raw)>5*1024*1024:
   flash('Envie somente PDFs de até 5 MB. Nenhum arquivo foi salvo.');return redirect(url_for('home',m='Pós-venda',edit=i))
  payload.append({'parent':i,'name':secure_filename(f.filename) or 'documento.pdf','content':base64.b64encode(raw).decode('ascii')})
 with db() as c:
  c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
  parent=c.execute('SELECT owner,data FROM records WHERE id=%s AND module=%s FOR UPDATE',(i,'Pós-venda')).fetchone()
  if not parent or (session['role']!='admin' and parent['owner']!=session['user']):abort(404)
  clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(parent['owner'],)).fetchall()}
  cid=linked_client(json.loads(parent['data']),parent['owner'],clients)
  if not cid:
   flash('Selecione o cliente em Arquivos integrados para vincular o PDF com segurança.');return redirect(url_for('home',m='Pós-venda',edit=i))
  p=json.loads(parent['data']);rid=crm_record_id(p.get('ID reserva CRM'))
  if not rid and p.get('Localizador'):
   matches=[r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Reservas' AND owner=%s",(parent['owner'],)).fetchall() if linked_client(json.loads(r['data']),r['owner'],clients)==cid and str(json.loads(r['data']).get('Localizador') or '')==str(p['Localizador'])]
   if len(matches)==1:rid=matches[0]['id']
  for d in payload:
   store_integrated_attachment(c,parent['owner'],cid,json.loads(clients[cid]['data']).get('Nome') or 'Cliente',base64.b64decode(d['content']),d['name'],rid,i,str(p.get('Localizador') or ''))
 flash('PDFs anexados.');return redirect(url_for('home',m='Pós-venda',edit=i))
@app.get('/pos-venda/pdf/<int:i>')
def get_post_pdf(i):
 return shared_download(i)

def post_sale(records,edit,q):
 rr=[r for r in records if r['module']=='Pós-venda' and (session['role']=='admin' or r['owner']==session['user'])]
 current=next((r for r in rr if r['id']==edit),None)
 with db() as c:
  docs=c.execute("SELECT id, data::jsonb->>'name' AS name, data::jsonb->>'parent' AS parent FROM records WHERE module=%s AND (%s OR owner=%s)",('PDF pós-venda',session['role']=='admin',session['user'])).fetchall()
 # Recover structured data from the matching reservation for older records.
 for r in rr:
  d=r['data']
  if d.get('Detalhes da reserva'):continue
  ref=str(d.get('Localizador') or '').strip()
  matches=[x['data']['Detalhes da reserva'] for x in records if x['module']=='Reservas' and x['owner']==r['owner'] and ref and str(x['data'].get('Localizador','')).strip()==ref and x['data'].get('Detalhes da reserva')]
  if len(matches)==1:d['Detalhes da reserva']=matches[0]
  else:
   # Legacy notes are not structured; display known segments without inventing fields.
   note=d.get('Observações','') or ''
   import re
   parts=re.split(r'\s*\|\s*(?=Aéreo:|PROGRAMA |Cobertura Cancelamento)',note)
   d['legacy_sections']=[{'label':('Hotel' if x.startswith('Hotel:') else 'Voos' if x.startswith('Aéreo:') else 'Proteção de cancelamento' if x.startswith('Cobertura') else 'Serviços e observações'),'value':x} for x in parts if x.strip()]
 return page(POST_SALE,rr=[r for r in rr if q in json.dumps(r['data'],ensure_ascii=False).lower()],current=current,docs=docs,fields=modules['Pós-venda'].split(','),q=q)
POST_SALE='''<section class="modulehero"><div><h2>Pós-venda</h2><p>Documentos e acompanhamento de viagens</p></div></section>{% for msg in get_flashed_messages() %}<article>{{msg}}</article>{% endfor %}<details class="editor" {% if current %}open{% endif %}><summary>{{'Editar pós-venda' if current else '+ Novo pós-venda'}}</summary><form method="post" action="/save"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="module" value="Pós-venda"><input type="hidden" name="id" value="{{current.id if current else ''}}"><div class="grid">{% for f in fields %}<div><label>{{f}}</label><input name="{{f}}" value="{{current.data.get(f,'') if current else ''}}" {% if loop.first %}required{% endif %}></div>{% endfor %}</div><button>Salvar pós-venda</button></form></details><p>Use Arquivos integrados abaixo para anexar documentos ao cliente.</p><form><input type="hidden" name="m" value="Pós-venda"><input name="q" value="{{q}}" placeholder="Buscar cliente ou destino"><button>Buscar</button></form>{% for r in rr %}<article class="recordcard"><div class="recordtitle"><span class="avatar">✈</span><div><h3>{{r.data.get('Cliente','')}}</h3><small>PÓS-VENDA</small></div></div><p>{{r.data.get('Destino','')}} · {{r.data.get('Etapa','')}}</p>{% if not r.data.get('Detalhes da reserva') %}<section class="bookingdetail"><h2>Dados da reserva</h2><div class="fieldgrid">{% for key in ['Localizador','Destino','Ida','Volta','Operadora','Etapa'] %}<div><label>{{key}}</label><div class="bookingvalue">{{r.data.get(key) or 'Não informado'}}</div></div>{% endfor %}</div>{% for part in r.data.legacy_sections %}<h3>{{part.label}}</h3><div class="bookingvalue">{{part.value}}</div>{% endfor %}<small>Registro antigo: detalhes completos dependem da confirmação original.</small></section>{% endif %}{% if r.data.get("Detalhes da reserva") %}{% set b=r.data["Detalhes da reserva"] %}<section class="bookingdetail"><h2>Dados da reserva</h2>{% if b.source_text is defined %}<p>Confira e complete os campos. Extração genérica parcial.</p><details><summary>Texto extraído</summary><pre style="white-space:pre-wrap">{{b.source_text}}</pre></details>{% endif %}<div class="fieldgrid">{% for key,label in [('ref','Reserva'),('operadora','Operadora'),('dest','Destino'),('hotel','Hotel'),('hloc','Localizador hotel'),('aloc','Localizador aéreo'),('ida','Embarque'),('volta','Retorno'),('total','Valor total (R$)')] %}<div><label>{{label}}</label><input readonly name="{{key}}" type="{{'date' if key in ['ida','volta'] else 'text'}}" value="{{b[key]}}"></div>{% endfor %}</div><h3>Hospedagem — horários</h3><div class="fieldgrid">{% for key,label in [("checkin","Check-in"),("checkout","Check-out")] %}<div><label>{{label}}</label><input readonly name="{{key}}" value="{{b.get(key,'')}}" placeholder="Não informado"></div>{% endfor %}</div>{% if b.quarto %}<p>Quarto: {{b.quarto}}</p>{% endif %}{% if b.cancelamento %}<p>{{b.cancelamento}}</p>{% endif %}<h3>Passageiros</h3><label>Titular da reserva</label><input readonly value="{{b.people[0].Nome if b.people else ''}}"><p>Os demais passageiros estão vinculados como acompanhantes.</p>{% for p in b.people %}<div class="fieldgrid"><div><label>Nome</label><input readonly name="nome{{loop.index0}}" value="{{p.Nome}}"></div><div><label>Nascimento</label><input readonly type="date" name="birth{{loop.index0}}" value="{{p.Nascimento}}"></div><div><label>CPF</label><input readonly name="cpf{{loop.index0}}" value="{{p.get('CPF','')}}" ></div><div><label>Passaporte</label><input readonly name="passaporte{{loop.index0}}" value="{{p.get('Passaporte','')}}" ></div><div><label>Validade do passaporte</label><input readonly name="validade{{loop.index0}}" value="{{p.get('Validade do passaporte','')}}" type="date"></div></div>{% endfor %}<h3>Voos</h3>{% for f in b.flights %}<input readonly name="flight{{loop.index0}}" value="{{f}}">{% endfor %}<h3>Serviços e passeios</h3>{% for p in b.services %}<div class="fieldgrid"><input readonly name="service{{loop.index0}}" value="{{p.nome}}"><input readonly type="date" name="service_date{{loop.index0}}" value="{{p.data}}"><input readonly name="service_loc{{loop.index0}}" value="{{p.localizador}}"></div>{% endfor %}<label>Proteção de cancelamento</label><input readonly name="protection" value="{{b.protection}}"></section>{% endif %}{% if can is not defined or can('Pós-venda:editar') %}<a class="btn" href="{{url_for('home',m='Pós-venda',edit=r.id)}}">Editar / anexar PDF</a>{% endif %}{% if shared_docs_by_record.get(r.id) %}<section class="bookingdetail"><h3>Documentos integrados</h3>{% for d in shared_docs_by_record.get(r.id,[]) %}<p>{% if can is not defined or can('Arquivos:baixar') %}<a href="{{url_for('shared_download',i=d.id)}}">Baixar {{d.name}}</a>{% endif %}</p>{% endfor %}</section>{% endif %}</article>{% endfor %}'''

# Quadro comercial: as etapas não alteram a carteira e o fechamento é atômico.
FUNNEL_STAGES=('Novo atendimento','Em atendimento','Cotação','Proposta enviada','Negociação','Fechamento','Perdido')
FUNNEL_COLORS=('#64748b','#1469b3','#7c3aed','#0e7490','#b45309','#15803d','#b91c1c')

def funnel_stage(value):
 v=crm_norm(value)
 aliases={
 'Novo atendimento':('novo','novo lead','lead','captacao','primeiro contato','novo atendimento','prospeccao','entrada'),
 'Em atendimento':('atendimento','em atendimento','contato','qualificacao','em andamento','contatado','aguardando atendimento'),
 'Cotação':('cotacao','orcamento','em cotacao','cotacao em andamento','orcamento em andamento'),
 'Proposta enviada':('proposta','proposta enviada','cotacao enviada','orcamento enviado','aguardando retorno'),
 'Negociação':('negociacao','em negociacao','follow-up','follow up','aguardando fechamento','aguardando pagamento'),
 'Fechamento':('fechamento','fechado','fechada','venda fechada','vendido','vendida','confirmada','confirmado','ganho','ganha','concluido','concluida','finalizado','finalizada','pago','paga'),
 'Perdido':('perdido','perdida','cancelado','cancelada','desistiu','recusado','recusada','sem interesse')}
 return next((stage for stage,values in aliases.items() if v in values),'Em atendimento' if v else 'Novo atendimento')

def close_funnel(c,i,data,owner,actor,role,legacy_closed=False):
 """Create the booked sale once; no payment, companion, or travel date is invented."""
 clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,)).fetchall()}
 cid=linked_client(data,owner,clients)
 if not cid:raise ValueError('Selecione a ficha do titular da negociação antes do fechamento.')
 person=json.loads(clients[cid]['data'])
 if not person.get('Nome'):raise ValueError('Informe o nome do titular na ficha do cliente.')
 reserves=c.execute("SELECT id,owner,data FROM records WHERE module='Reservas' AND owner=%s",(owner,)).fetchall()
 linked_id=crm_record_id(data.get('ID reserva CRM'))
 reverse=[r for r in reserves if crm_record_id(json.loads(r['data']).get('ID funil CRM'))==i]
 if len(reverse)>1:raise ValueError('Mais de uma reserva vinculada à negociação. Solicite revisão ao administrador.')
 if linked_id or reverse:
  existing=next((r for r in reserves if r['id']==(linked_id or reverse[0]['id'])),None)
  if not existing or (reverse and reverse[0]['id']!=existing['id']):raise ValueError('O vínculo da reserva está inconsistente. Solicite revisão ao administrador.')
  booking=json.loads(existing['data'])
  if linked_client(booking,owner,clients)!=cid or crm_record_id(booking.get('ID funil CRM')) not in (None,i):
   raise ValueError('A reserva vinculada pertence a outra negociação ou titular.')
  if not booking.get('ID funil CRM'):
   booking['ID funil CRM']=str(i);update_record(c,existing['id'],booking)
  rid=existing['id']
 else:
  ref=str(data.get('Localizador') or '').strip()
  matches=[r for r in reserves if ref and crm_norm(json.loads(r['data']).get('Localizador'))==crm_norm(ref)]
  if len(matches)>1:raise ValueError('Localizador duplicado. Solicite revisão ao administrador.')
  if matches:
   existing=matches[0];booking=json.loads(existing['data'])
   if linked_client(booking,owner,clients)!=cid or booking.get('ID funil CRM') or not confirmed_sale(booking) or cancelled_reservation(booking):
    raise ValueError('O localizador corresponde a uma reserva incompatível ou já vinculada. Confira na aba Reservas.')
   rid=existing['id'];booking['ID funil CRM']=str(i);update_record(c,rid,booking)
  else:
   if legacy_closed and not ref and any(linked_client(json.loads(r['data']),owner,clients)==cid for r in reserves):
    raise ValueError('Este fechamento antigo pode já ter uma reserva. Informe o localizador correspondente na edição para evitar duplicidade.')
   amount=parse_sale_amount(data.get('Valor'))
   if amount is None or not 0<amount<Decimal('100000000'):raise ValueError('Informe o valor total da venda antes do fechamento.')
   dest=str(data.get('Destino') or '').strip()
   if not dest:raise ValueError('Informe o destino antes do fechamento.')
   ida=passenger_date(data.get('Ida'));volta=passenger_date(data.get('Volta'))
   if (data.get('Ida') and not ida) or (data.get('Volta') and not volta) or (ida and volta and ida>volta):raise ValueError('Confira as datas de embarque e desembarque.')
   when=sale_date(data)
   if data.get('Data da venda') and not when:raise ValueError('Confira a data em que a venda foi fechada.')
   if legacy_closed and not when:raise ValueError('Informe a data da venda antiga antes de criar uma reserva para ela.')
   today=datetime.now(ZoneInfo('America/Sao_Paulo')).date()
   if when and when>today:raise ValueError('A data da venda não pode estar no futuro.')
   booking={'Cliente':person['Nome'],'ID cliente CRM':str(cid),'ID funil CRM':str(i),'Destino':dest,'Localizador':ref,'Ida':ida,'Volta':volta,'Valor':str(amount.quantize(Decimal('.01'))),'Situação':'Confirmada','Vendedor da venda':owner,'Data da venda':(when or today).isoformat(),'Passageiros':person['Nome'],'Dependentes vinculados':[],'Observações':str(data.get('Observações') or ''),'Documentação da viagem':'Aguardando voucher'}
   rid=insert_record(c,'Reservas',booking,owner)
 data.update({'Etapa':'Fechamento','ID cliente CRM':str(cid),'Cliente':person['Nome'],'ID reserva CRM':str(rid)})
 if booking.get('Data da venda'):data['Data da venda']=booking['Data da venda']
 update_record(c,i,data)
 return rid

@app.post('/funil/etapa')
def funnel_move():
 role=session['role'];actor=session['user']
 if role not in ('admin','agent','commercial'):abort(403)
 i=request.form.get('id',type=int);stage='Fechamento' if request.form.get('action')=='close' else request.form.get('stage','')
 if not i or stage not in FUNNEL_STAGES:abort(400)
 q=request.form.get('q','')[:300]
 try:
  with db() as c:
   c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
   r=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Funil' FOR UPDATE",(i,)).fetchone()
   if not r or (role=='agent' and r['owner']!=actor):abort(404)
   data=json.loads(r['data']);old_stage=funnel_stage(data.get('Etapa'))
   if stage=='Fechamento':return redirect(url_for('home',m='Funil',edit=i,closing=1,q=q))
   else:
    if data.get('ID reserva CRM'):raise ValueError('A negociação já gerou uma reserva. Alterações da venda devem ser feitas na reserva.')
    data['Etapa']=stage;update_record(c,i,data);rid=None
  if rid:
   flash('Venda fechada! Inclua agora o voucher ou a confirmação na reserva vinculada.')
   return redirect(url_for('home',m='Reservas',record=rid))
  flash('Etapa atualizada.')
 except ValueError as exc:flash(str(exc),'error')
 return redirect(url_for('home',m='Funil',q=q))

FUNNEL_BOARD_PAGE='''
<style>
.fn-toolbar{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.fn-toolbar form{flex:1;min-width:230px;margin:0}.fn-board{display:flex;gap:14px;overflow-x:auto;padding:4px 3px 20px;scroll-snap-type:x proximity;align-items:flex-start}.fn-stage{flex:0 0 282px;min-width:0;background:#eaf0f7;border:1px solid #dce5f0;border-radius:18px;padding:12px;scroll-snap-align:start;min-height:320px}.fn-stage-head{display:flex;align-items:center;justify-content:space-between;border-top:5px solid var(--stage);padding:10px 2px 6px;margin-bottom:9px}.fn-stage-head h3{font-size:15px;margin:0;color:#18334f}.fn-count{display:inline-grid;place-items:center;background:white;border-radius:12px;min-width:28px;padding:3px;font-weight:700}.fn-card{background:white;border:1px solid #e0e8f2;border-radius:14px;margin:10px 0;padding:13px;box-shadow:0 3px 8px #12375d0c;overflow-wrap:anywhere}.fn-card h4{font-size:16px;margin:0 0 3px}.fn-card p{margin:5px 0}.fn-card dl{display:grid;gap:6px;margin:10px 0}.fn-card dt{font-size:11px;color:#536980}.fn-card dd{margin:0;font-size:13px;font-weight:600}.fn-card form{margin:10px 0 0;padding:0;background:transparent;border:0}.fn-card select{margin:4px 0 8px}.fn-card button,.fn-card a{font-size:12px}.fn-actions{display:flex;gap:7px;flex-wrap:wrap}.fn-card .cg-primary{display:flex;justify-content:center}.fn-total{font-size:13px;color:#536980;margin:0 0 10px}.fn-empty{border:1px dashed #bfcddd;border-radius:12px;padding:17px 10px;text-align:center;color:#64748b;font-size:13px}.fn-state{font-size:12px;background:#fff0cb;color:#704c00;border-radius:8px;padding:6px 8px;margin:8px 0}.fn-closed{color:#137348;font-weight:700}.fn-card .cg-outline{padding:7px 10px}.fn-card [data-close]{background:#15803d;color:white}.fn-scrollnote{font-size:12px;color:#536980;margin:9px 0}.fn-move{display:flex;gap:7px;align-items:center}.fn-move select{flex:1;min-width:0}.fn-move button{white-space:nowrap}
</style>
<section class="cg-heading"><div><h2>Funil de vendas</h2><p>Organize o atendimento do primeiro contato ao fechamento da viagem.</p></div>{% if can is not defined or can('Funil:criar') %}<a class="cg-primary" href="{{url_for('home',m='Funil',new=1,q=q)}}">＋ Novo atendimento</a>{% endif %}</section>
{% for msg in get_flashed_messages() %}<p class="cg-note" role="status">{{msg}}</p>{% endfor %}
<div class="fn-toolbar"><form method="get" class="cg-search"><input type="hidden" name="m" value="Funil"><input name="q" value="{{q}}" placeholder="Buscar cliente, destino ou responsável" aria-label="Pesquisar negociações"><button>Buscar</button>{% if q %}<a class="cg-outline" href="{{url_for('home',m='Funil')}}">Limpar</a>{% endif %}</form><span>{{count}} negociação(ões)</span></div>
<p class="fn-scrollnote">Deslize horizontalmente para ver todas as etapas. Escolha a próxima etapa em cada cartão. Ao fechar, importe e confira o voucher na ficha antes de confirmar a venda.</p>
<div class="fn-board" role="region" aria-label="Etapas do funil de vendas" tabindex="0">
{% for col in columns %}<section class="fn-stage" style="--stage:{{col.color}}"><div class="fn-stage-head"><h3>{{col.name}}</h3><span class="fn-count">{{col.cards|length}}</span></div><p class="fn-total">{{col.total}}</p>
{% for r in col.cards %}<article class="fn-card"><h4>{{r.data.get('Cliente') or 'Titular a vincular'}}</h4><p>{{r.data.get('Destino') or 'Destino a definir'}}</p><small>Responsável: {{r.owner}}</small><dl><div><dt>Valor da negociação</dt><dd>{{r.value_label}}</dd></div>{% if r.data.get('Próximo contato') %}<div><dt>Próximo contato</dt><dd>{{r.data['Próximo contato']}}</dd></div>{% endif %}{% if r.data.get('Ida') or r.data.get('Volta') %}<div><dt>Embarque • Desembarque</dt><dd>{{r.data.get('Ida') or 'A definir'}} • {{r.data.get('Volta') or 'A definir'}}</dd></div>{% endif %}</dl>
{% if r.original_stage and r.original_stage!=col.name %}<div class="fn-state">Etapa anterior: {{r.original_stage}}</div>{% endif %}
<div class="fn-actions">{% if can is not defined or can('Funil:editar') %}<a class="cg-outline" href="{{url_for('home',m='Funil',edit=r.id,q=q)}}">Editar ficha</a>{% endif %}</div>
{% if r.reservation_id %}<p class="fn-closed">Reserva vinculada{% if r.reservation_status %} • {{r.reservation_status}}{% endif %}</p><a class="cg-primary" href="{{url_for('home',m='Reservas',record=r.reservation_id)}}">Abrir reserva e voucher ›</a>
{% else %}<form method="post" action="{{url_for('funnel_move')}}"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="id" value="{{r.id}}"><input type="hidden" name="q" value="{{q}}">{% if col.name=='Fechamento' %}<input type="hidden" name="stage" value="Fechamento"><p class="fn-state">Fechamento anterior sem reserva vinculada.</p>{% if can is not defined or (can('Funil:fechar') and can('Funil:editar')) %}<button data-close>Criar ou vincular reserva</button>{% endif %}{% else %}{% if can is not defined or can('Funil:mover') %}<label for="stage-{{r.id}}">Mover para</label><div class="fn-move"><select id="stage-{{r.id}}" name="stage">{% for stage in stages %}<option {{'selected' if stage==col.name else ''}}>{{stage}}</option>{% endfor %}</select><button>Mover</button></div>{% endif %}{% if col.name!='Perdido' and (can is not defined or (can('Funil:fechar') and can('Funil:editar'))) %}<button name="action" value="close" data-close>Fechar venda</button>{% endif %}{% endif %}</form>{% endif %}</article>{% else %}<div class="fn-empty">Nenhum atendimento nesta etapa.</div>{% endfor %}
</section>{% endfor %}</div>
<script>document.querySelectorAll('.fn-card [data-close]').forEach(b=>b.addEventListener('click',e=>{if(!confirm('Abrir a ficha de fechamento para importar o voucher?'))e.preventDefault();else if(b.value==='close'){const s=b.form.querySelector('select[name="stage"]');if(s)s.value='Fechamento';}}));document.querySelectorAll('.fn-card form').forEach(f=>f.addEventListener('submit',e=>{const s=f.querySelector('select[name="stage"]');if(s&&s.value==='Fechamento'&&!(e.submitter&&e.submitter.hasAttribute('data-close'))&&!confirm('Abrir a ficha de fechamento?'))e.preventDefault();}));</script>
'''

def funnel_board(records):
 q=request.args.get('q','').strip()[:300]
 groups={s:[] for s in FUNNEL_STAGES}
 reservation_map={r['id']:r for r in records if r['module']=='Reservas'}
 for r in records:
  if r['module']!='Funil' or crm_norm(q) not in crm_norm(json.dumps(r['data'],ensure_ascii=False)+' '+str(r['owner'])):continue
  d=r['data'];rid=crm_record_id(d.get('ID reserva CRM'));stage='Fechamento' if rid else funnel_stage(d.get('Etapa'))
  booking=reservation_map.get(rid)
  if booking and booking['owner']==r['owner']:
   d=dict(d,**{k:booking['data'][k] for k in ('Destino','Valor','Ida','Volta','Cliente') if k in booking['data']})
  amount=parse_sale_amount(d.get('Valor'))
  groups[stage].append(dict(r,data=d,reservation_status=booking['data'].get('Situação','') if booking else '',value_label=br_money(amount) if amount is not None else 'A definir',reservation_id=rid,original_stage=str(d.get('Etapa') or '')))
 cols=[dict(name=s,color=color,cards=groups[s],total=br_money(sum((sale_value(r['data'].get('Valor')) for r in groups[s]),Decimal(0)))) for s,color in zip(FUNNEL_STAGES,FUNNEL_COLORS)]
 return page(FUNNEL_BOARD_PAGE,m='Funil',columns=cols,stages=FUNNEL_STAGES,q=q,count=sum(len(v) for v in groups.values()))

@app.post('/save')
def save():
 m=request.form.get('module')
 if m not in modules:abort(400)
 if m=='Funil' and request.files.get('voucher') and request.files['voucher'].filename:
  flash('Use Importar e ler voucher para conferir o arquivo antes de salvar.','error')
  fid=request.form.get('id',type=int)
  return redirect(url_for('home',m='Funil',edit=fid,closing=1) if fid else url_for('home',m='Funil',new=1,closing=1))
 fields={f:request.form.get(f,'') for f in modules[m].split(',') if f in request.form}
 i=request.form.get('id',type=int);original_id=i;closed_rid=None
 q=request.form.get('gallery_q','')[:300];offset=max(0,request.form.get('gallery_offset',0,type=int))
 actor=session['user'];role=session['role'];commercial=role=='commercial'
 if commercial:
  if m not in COMMERCIAL_EDIT_FIELDS or (not i and m not in COMMERCIAL_CREATE_MODULES):abort(403)
  fields={k:v for k,v in fields.items() if k in COMMERCIAL_EDIT_FIELDS[m]}
 try:
  with db() as c:
   if commercial and m=='Clientes' and not i:c.execute('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE')
   c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
   if i:
    previous=c.execute('SELECT data,owner FROM records WHERE id=%s AND module=%s FOR UPDATE',(i,m)).fetchone()
    if not previous or (role=='agent' and previous['owner']!=actor):abort(404)
    old=json.loads(previous['data']);data=dict(old);data.update(fields);owner=previous['owner']
   else:old={};data=fields;owner=actor
   if commercial and m=='Clientes' and not i:
    owner=request.form.get('customer_owner','').strip()
    if not owner or not c.execute("SELECT 1 FROM users WHERE name=%s AND role='agent'",(owner,)).fetchone():
     raise ValueError('Selecione o vendedor responsável antes de cadastrar o cliente.')
   if m=='Clientes':
    if not str(data.get('Nome') or '').strip():raise ValueError('Informe o nome completo do titular.')
    if not i or fingerprint(old)!=fingerprint(data):
     if customer_candidates(c,data,i):raise ValueError('Já existe um cadastro correspondente ao titular. Pesquise na aba Clientes ou solicite revisão ao administrador.')
    deps=old.get('Dependentes vinculados',[])
    if not isinstance(deps,list):raise ValueError('Revise os acompanhantes anteriores.')
    deps=[dict(x) for x in deps if isinstance(x,dict)]
    if i:
     for idx,dep in enumerate(deps):
      for key in ('Nome','Nascimento','CPF','Passaporte','Validade do passaporte','Parentesco'):
       field=f'dep_{idx}_{key}'
       if field in request.form:
        dep[key]=request.form[field].strip()
      if not dep.get('Nome'):raise ValueError('Informe o nome de todos os acompanhantes existentes.')
    data['Dependentes vinculados']=merge_companions(deps,companion_names(request.form.get('new_companions')),data)
   if m in LINKED_MODULES:
    client_id=request.form.get('client_ref',type=int)
    existing_id=crm_record_id(old.get('ID cliente CRM') or old.get('client'))
    if commercial and i and not existing_id:
     owner_clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,)).fetchall()}
     existing_id=linked_client(old,owner,owner_clients)
    if existing_id and client_id and client_id!=existing_id:raise ValueError('O vínculo deste registro já existe. Para trocar de titular, solicite revisão administrativa.')
    client_id=client_id or existing_id
    if not client_id and (m=='Reservas' and not i or commercial and m=='Funil'):raise ValueError('Selecione a ficha do titular antes de cadastrar a negociação ou reserva.')
    if client_id:
     client=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Clientes'",(client_id,)).fetchone()
     if not client or (role=='agent' and client['owner']!=actor):abort(404)
     if i and client['owner']!=owner:raise ValueError('O titular deve pertencer à carteira deste registro.')
     if not i:owner=client['owner']
     person=json.loads(client['data']);data['ID cliente CRM']=str(client_id);data['Cliente']=person.get('Nome','')
     if m=='Reservas':
      companions=companion_names(request.form.get('new_companions'))
      if not i and not companions:data['Passageiros']=person.get('Nome','')
      if companions:
       person['Dependentes vinculados']=merge_companions(person.get('Dependentes vinculados',[]),companions,person)
       data['Dependentes vinculados']=merge_companions(data.get('Dependentes vinculados',[]),companions,person)
       if old.get('Passageiros') and not old.get('Dependentes vinculados') and not old.get('Detalhes da reserva'):data['Passageiros anteriores']=old['Passageiros']
       data['Passageiros']=', '.join(str(x.get('Nome','')) for x in [person]+data['Dependentes vinculados'])
       update_record(c,client_id,person)
   if m=='Funil':
    data['Etapa']=funnel_stage(data.get('Etapa'))
    if data['Etapa']=='Fechamento':require_permission('Funil:fechar')
    elif i and data['Etapa']!=funnel_stage(old.get('Etapa')):require_permission('Funil:mover')
    if old.get('ID reserva CRM'):
     if data['Etapa']!='Fechamento':raise ValueError('A venda já possui reserva. Altere a situação na reserva.')
     if any(str(data.get(k) or '')!=str(old.get(k) or '') for k in ('Destino','Valor','Ida','Volta','Localizador','Data da venda')):
      raise ValueError('Negociação fechada: os dados da viagem e o valor devem ser ajustados na reserva.')
   if m=='Reservas':
    detail=existing_booking_view(old)
    for field,key in [('Localizador','ref'),('Destino','dest'),('Ida','ida'),('Volta','volta'),('Valor','total')]:
     if field in fields:detail[key]=fields[field]
    for field,key in RESERVATION_DETAIL_FIELDS.items():
     if field in fields and fields[field].strip():
      detail[key]=fields[field].strip()
      if key in ('checkin','checkout'):
       detail[key+'_date']=voucher_unique(voucher_date_parts(detail[key]));detail[key+'_time']=voucher_unique(voucher_time_parts(detail[key]))
    if fields.get('Aéreo'):detail['flights']=list(dict.fromkeys(detail.get('flights',[])+[x.strip() for x in fields['Aéreo'].splitlines() if x.strip()]))[:100]
    if fields.get('Serviços'):detail['services']=merge_services(detail.get('services',[]),[{'nome':x.strip()} for x in fields['Serviços'].splitlines() if x.strip()])
    if any(detail.get(k) for k in ('hotel','flights','services','protection','quarto','regime','aloc','hloc')):data['Detalhes da reserva']=detail
    ref=crm_norm(data.get('Localizador'))
    if ref and (not i or crm_norm(old.get('Localizador'))!=ref):
     if any(r['id']!=i and crm_norm(json.loads(r['data']).get('Localizador'))==ref for r in c.execute("SELECT id,data FROM records WHERE module='Reservas' AND owner=%s",(owner,))):raise ValueError('Este localizador já está cadastrado. Abra a reserva existente para acrescentar passageiros.')
    sale_owner=request.form.get('sale_owner','')
    if role=='admin' and sale_owner:
     if not c.execute("SELECT 1 FROM users WHERE role='agent' AND name=%s",(sale_owner,)).fetchone():abort(400)
     data['Vendedor da venda']=sale_owner
    elif not commercial and confirmed_sale(data) and not data.get('Vendedor da venda'):data['Vendedor da venda']=owner
    if not commercial and confirmed_sale(data) and not confirmed_sale(old):require_permission('Funil:fechar')
    if not commercial and confirmed_sale(data) and not confirmed_sale(old) and not any(data.get(k) for k in ('Data da venda','Data de venda','Data Venda','Data venda')):
     data['Data da venda']=datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()
   if commercial and m=='Clientes' and i and str(old.get('Nome') or '')!=str(data.get('Nome') or ''):
    pin_customer_rename(c,i,owner,old,data)
   if i:update_record(c,i,data)
   else:i=insert_record(c,m,data,owner)
   if commercial and m=='Reservas' and original_id:
    sync_operational_reservation(c,i,owner,data,old,fields)
   if m=='Funil' and data['Etapa']=='Fechamento':
    closed_rid=close_funnel(c,i,data,owner,actor,role,legacy_closed=bool(original_id and funnel_stage(old.get('Etapa'))=='Fechamento'))
 except ValueError as exc:
  i=original_id
  flash(str(exc),'error')
  return redirect(url_for('home',m=m,edit=i,q=q,offset=offset) if i else url_for('home',m=m,new=1,q=q,offset=offset,client_ref=request.form.get('client_ref',type=int)))
 if closed_rid:
  flash('Venda fechada! Inclua agora o voucher na reserva vinculada.')
  return redirect(url_for('home',m='Reservas',record=closed_rid))
 flash('Cadastro salvo com sucesso.' if m=='Clientes' else 'Registro salvo com sucesso.')
 return redirect(url_for('home',m=m,client=i,q=q,offset=offset) if m=='Clientes' else url_for('home',m=m,record=i,q=q,offset=offset))
@app.post('/delete/<int:i>')
def delete(i):
 if session['role']!='admin':abort(403)
 with db() as c:
  c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
  row=c.execute('SELECT module,data FROM records WHERE id=%s',(i,)).fetchone()
  data=json.loads(row['data']) if row else {}
  if row and ((row['module']=='Funil' and data.get('ID reserva CRM')) or (row['module']=='Reservas' and data.get('ID funil CRM'))):
   flash('Registro vinculado a uma venda. Altere a situação na reserva em vez de apagar o histórico.','error')
   return redirect(url_for('home',m=row['module']))
  c.execute('DELETE FROM records WHERE id=%s',(i,))
 if request.form.get('return_module') in modules:return redirect(url_for('home',m=request.form.get('return_module'),q=request.form.get('gallery_q','')[:300],offset=max(0,request.form.get('gallery_offset',0,type=int))))
 return redirect('/')
def sync_operational_reservation(c,rid,owner,data,old,fields):
 clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,)).fetchall()}
 cid=linked_client(data,owner,clients)
 if not cid:return
 oldref=crm_norm(old.get('Localizador'))
 posts=[]
 for row in c.execute("SELECT id,owner,data FROM records WHERE module='Pós-venda' AND owner=%s",(owner,)).fetchall():
  post=json.loads(row['data'])
  if linked_client(post,owner,clients)!=cid:continue
  explicit=crm_record_id(post.get('ID reserva CRM'))
  if explicit==rid or (not post.get('ID reserva CRM') and oldref and crm_norm(post.get('Localizador'))==oldref):posts.append((row,post))
 if len(posts)!=1:return
 row,post=posts[0];post['ID reserva CRM']=str(rid);post['ID cliente CRM']=str(cid)
 for key in ('Destino','Localizador','Ida','Volta','Operadora'):
  if key in fields:post[key]=data[key]
 if isinstance(data.get('Detalhes da reserva'),dict):post['Detalhes da reserva']=data['Detalhes da reserva']
 update_record(c,row['id'],post)

def pin_customer_rename(c,cid,owner,old,new):
 # Resolve legacy links against the previous customer identity under the records lock.
 clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,)).fetchall()}
 for r in c.execute("SELECT id,module,owner,data FROM records WHERE owner=%s AND module IN ('Funil','Reservas','Pós-venda','Documentos','Financeiro')",(owner,)).fetchall():
  data=json.loads(r['data'])
  if linked_client(data,owner,clients)!=cid:continue
  data['ID cliente CRM']=str(cid)
  # Keep financial amounts, payment states, and historical booking passenger identities intact.
  if r['module']!='Financeiro' and 'Cliente' in data:data['Cliente']=new['Nome']
  update_record(c,r['id'],data)

def team_redirect(message,category='success'):
 flash(message,category)
 return redirect(url_for('home',m='Vendedores'))
@app.post('/users')
def users():
 if session['role']!='admin':abort(403)
 p=request.form.get('password','');role=request.form.get('role');name=request.form.get('name','').strip()
 if not 12<=len(p)<=256 or not 1<=len(name)<=100 or role not in ('admin','agent','commercial'):
  return team_redirect('Informe um login válido e uma senha de 12 a 256 caracteres.','error')
 s=secrets.token_hex(16)
 try:
  with db() as c:
   created=c.execute('INSERT INTO users (name,salt,pw,role) VALUES(%s,%s,%s,%s) ON CONFLICT (name) DO NOTHING RETURNING name',(name,s,hashpw(p,s),role)).fetchone()
 except psycopg.IntegrityError:
  app.logger.warning('Restrição de integridade ao cadastrar usuário',exc_info=True)
  return team_redirect('O banco recusou o cadastro. Consulte o administrador técnico.','error')
 if not created:return team_redirect('Este login já está cadastrado. Escolha outro ou redefina a senha na lista.','error')
 return team_redirect('Usuário cadastrado com sucesso.')
@app.post('/users/reset')
def reset_user():
 if session['role']!='admin':abort(403)
 name=request.form.get('name','');p=request.form.get('password','')
 if not 12<=len(p)<=256:return team_redirect('A senha deve ter de 12 a 256 caracteres.','error')
 s=secrets.token_hex(16)
 with db() as c:
  updated=c.execute("UPDATE users SET salt=%s,pw=%s WHERE name=%s AND role IN ('agent','commercial') RETURNING name",(s,hashpw(p,s),name)).fetchone()
 if not updated:return team_redirect('Usuário não encontrado.','error')
 return team_redirect('Senha do usuário atualizada com sucesso.')
# Backup integral dos dados do CRM, sem senhas ou variáveis de ambiente.
import gzip
import tempfile
import zlib

BACKUP_FORMAT = 'clube-turismo-crm-backup'
BACKUP_UPLOAD_LIMIT = 25 * 1024 * 1024
BACKUP_EXPANDED_LIMIT = 100 * 1024 * 1024
BACKUP_TEMP_MODULE = 'PDF importação temporária'
BACKUP_PAGE = '''
<section class="modulehero"><div><h2>Backup do sistema</h2><p>Proteja os dados de toda a sua equipe.</p></div></section>
{% for category,message in get_flashed_messages(with_categories=true) %}
<article role="{{'alert' if category=='error' else 'status'}}" style="border-left:5px solid {{'#b42318' if category=='error' else '#16845b'}}"><strong>{{message}}</strong></article>
{% endfor %}
<div class="grid">
<article><small>Registros no CRM</small><h2>{{total}}</h2></article>
<article><small>Arquivos anexados</small><h2>{{documents}}</h2></article>
<article><small>Usuários da equipe</small><h2>{{users_count}}</h2></article>
</div>
<div class="fieldgrid">
<article><h2>⬇ Exportar backup</h2><p>Baixe uma cópia de todos os módulos, inclusive registros históricos, dependentes, documentos e cadastros dos vendedores.</p>
<p><a class="btn" href="{{url_for('export')}}">Baixar backup completo</a></p><small>Arquivo .json.gz compactado. Guarde-o em local privado: ele contém dados pessoais dos clientes.</small></article>
<article><h2>⬆ Importar backup</h2><p>Restaure uma cópia exportada pelo CRM. Os dados atuais serão mantidos; os registros recuperados não substituirão os já existentes.</p>
<form method="post" action="{{url_for('restore_backup')}}" enctype="multipart/form-data" style="padding:0;margin:12px 0;box-shadow:none;border:0">
<input type="hidden" name="csrf" value="{{session.csrf}}">
<label for="backupfile">Selecione o arquivo de backup</label>
<input id="backupfile" name="file" type="file" accept=".json,.gz,.json.gz" required>
<small>JSON ou JSON.GZ do CRM. Até 25 MB no envio e 100 MB descompactado.</small>
<label style="display:flex;align-items:flex-start;gap:8px;margin:14px 0"><input name="confirm" value="1" type="checkbox" required style="width:auto;margin:5px 0">Confirmo que quero recuperar os registros, sem excluir os dados atuais.</label>
<button type="submit">Importar e restaurar backup</button>
</form></article>
</div>
<article><h3>O que é protegido</h3><div class="fieldgrid">{% for module,count in counts %}<div>✓ {{module}} <strong style="float:right">{{count}}</strong></div>{% endfor %}</div>
<p><small>Senhas, chaves de acesso e configurações externas do servidor não são exportadas. Usuários recuperados precisam de uma senha definida pelo administrador em Vendedores. Permissões existentes não são alteradas. Backups antigos sem identificação de origem podem gerar cópias se os registros já tiverem sido alterados.</small></p></article>
'''

def backup_page():
 if session.get('role') != 'admin': abort(403)
 with db() as c:
  counts = c.execute('SELECT module, COUNT(*) AS total FROM records WHERE module<>%s GROUP BY module ORDER BY module',(BACKUP_TEMP_MODULE,)).fetchall()
  users_count = c.execute('SELECT COUNT(*) AS total FROM users').fetchone()['total']
 data = {r['module']:r['total'] for r in counts}
 return page(BACKUP_PAGE, total=sum(data.values()), documents=data.get('PDF pós-venda',0),
             users_count=users_count, counts=sorted(data.items()))

def backup_identity(c):
 # Uma identificação aleatória, sem dados pessoais, distingue bancos de dados.
 c.execute('CREATE TABLE IF NOT EXISTS crm_backup_identity (singleton BOOLEAN PRIMARY KEY CHECK (singleton), source TEXT NOT NULL)')
 c.execute('INSERT INTO crm_backup_identity(singleton,source) VALUES(TRUE,%s) ON CONFLICT (singleton) DO NOTHING',(secrets.token_hex(24),))
 c.execute('CREATE TABLE IF NOT EXISTS crm_backup_map (source TEXT NOT NULL, source_id BIGINT NOT NULL, record_id BIGINT NOT NULL, PRIMARY KEY(source,source_id))')
 return c.execute('SELECT source FROM crm_backup_identity WHERE singleton=TRUE').fetchone()['source']

def backup_json(value):
 return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

@app.get('/backup/exportar')
@app.get('/export')
def export():
 if session.get('role') != 'admin': abort(403)
 from datetime import timezone
 out = tempfile.SpooledTemporaryFile(max_size=4*1024*1024, mode='w+b')
 try:
  with db() as c: source = backup_identity(c)
  with db() as c:
   c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
   team = [dict(r) for r in c.execute('SELECT name,role,permissions FROM users ORDER BY name')]
   meta = dict(format=BACKUP_FORMAT,version=1,source=source,
               exported_at=datetime.now(timezone.utc).isoformat(),users=team)
   with gzip.GzipFile(fileobj=out,mode='wb',mtime=0) as compressed:
    compressed.write((backup_json(meta)[:-1]+',"records":[').encode('utf-8'))
    first = True
    with c.cursor(name='crm_backup_export') as cursor:
     cursor.execute('SELECT id,module,data,owner FROM records WHERE module<>%s ORDER BY id',(BACKUP_TEMP_MODULE,))
     for row in cursor:
      record=dict(row); record['data']=json.loads(record['data'])
      if not first: compressed.write(b',')
      compressed.write(backup_json(record).encode('utf-8')); first=False
    compressed.write(b']}')
  out.seek(0)
  stamp=datetime.now(ZoneInfo('America/Sao_Paulo')).strftime('%Y-%m-%d_%H-%M')
  response=send_file(out,mimetype='application/gzip',as_attachment=True,download_name=f'backup-crm-clube-turismo-{stamp}.json.gz')
  response.headers['X-Content-Type-Options']='nosniff'
  response.call_on_close(out.close)
  return response
 except Exception as exc:
  out.close()
  app.logger.error('Exportação do backup: %s',type(exc).__name__)
  flash('Não foi possível exportar. Nenhum dado foi alterado. Tente novamente.','error')
  return redirect(url_for('home',m='Backup do Sistema'))

def backup_id(value):
 if isinstance(value,bool): raise ValueError('Identificador inválido.')
 if isinstance(value,str) and value.isascii() and value.isdigit(): value=int(value)
 if not isinstance(value,int) or not 0 < value < 2**53: raise ValueError('Identificador inválido.')
 return value

def backup_name(value):
 if not isinstance(value,str) or not 1<=len(value)<=100 or value!=value.strip() or '\x00' in value:
  raise ValueError('O backup contém um usuário inválido.')
 value.encode('utf-8')
 return value

class PermissionBackupTeam(dict):
 def __init__(self):super().__init__();self.permissions={}

def backup_parse(raw):
 if len(raw)>BACKUP_UPLOAD_LIMIT: raise ValueError('O arquivo excede o limite de 25 MB.')
 if raw.startswith(b'\x1f\x8b'):
  with gzip.GzipFile(fileobj=io.BytesIO(raw),mode='rb') as f: raw=f.read(BACKUP_EXPANDED_LIMIT+1)
 if not raw or len(raw)>BACKUP_EXPANDED_LIMIT: raise ValueError('Arquivo vazio ou acima de 100 MB descompactado.')
 payload=json.loads(raw.decode('utf-8-sig'))
 team=PermissionBackupTeam()
 if isinstance(payload,dict) and payload.get('format')==BACKUP_FORMAT:
  if payload.get('version')!=1: raise ValueError('Versão de backup não suportada.')
  source=payload.get('source')
  if not isinstance(source,str) or len(source)!=48 or any(ch not in '0123456789abcdef' for ch in source):
   raise ValueError('Identificação de origem inválida.')
  raw_users=payload.get('users')
  if not isinstance(raw_users,list) or len(raw_users)>5000: raise ValueError('Lista de usuários inválida.')
  for u in raw_users:
   if not isinstance(u,dict) or u.get('role') not in ('admin','agent','commercial'): raise ValueError('Cadastro de usuário inválido.')
   name=backup_name(u.get('name'));team[name]=u['role']
   if u.get('permissions') is not None and u['role'] in ('agent','commercial'):
    raw_permissions=u['permissions']
    try:values=json.loads(raw_permissions) if isinstance(raw_permissions,str) else raw_permissions
    except (ValueError,TypeError):raise ValueError('Permissões de usuário inválidas.')
    if not isinstance(values,list) or any(not isinstance(x,str) for x in values):raise ValueError('Permissões de usuário inválidas.')
    team.permissions[name]=json.dumps(sorted(effective_permissions(u['role'],values)),ensure_ascii=False)
  items=payload.get('records')
 elif isinstance(payload,list):
  source='legacy:'+hashlib.sha256(raw).hexdigest();items=payload
 else: raise ValueError('Formato não reconhecido. Use o backup exportado pelo CRM (JSON ou JSON.GZ).')
 if not isinstance(items,list) or len(items)>100000: raise ValueError('Lista de registros inválida ou acima de 100.000 registros.')
 records={}
 for item in items:
  if not isinstance(item,dict): raise ValueError('Registro inválido.')
  rid=backup_id(item.get('id'));module=item.get('module')
  if not isinstance(module,str) or not module.strip() or len(module)>150 or '\x00' in module: raise ValueError('Módulo inválido.')
  if module==BACKUP_TEMP_MODULE: continue
  if rid in records: raise ValueError('O backup contém identificadores repetidos.')
  owner=backup_name(item.get('owner'));data=item.get('data')
  if isinstance(data,str): data=json.loads(data)
  if not isinstance(data,dict): raise ValueError('Dados de registro inválidos.')
  # Também valida números e texto antes de qualquer escrita no banco.
  backup_json(data).encode('utf-8')
  if module=='PDF pós-venda':
   if not isinstance(data.get('name'),str) or not data['name'] or not isinstance(data.get('content'),str):
    raise ValueError('Um anexo está incompleto.')
   try: base64.b64decode(data['content'],validate=True)
   except Exception: raise ValueError('Um anexo está corrompido.') from None
  team.setdefault(owner,'agent')
  records[rid]=dict(id=rid,module=module,owner=owner,data=data)
 return source,team,records

def backup_remap(row, records, mapping):
 """Religa as chaves do CRM, não os identificadores históricos externos."""
 data=dict(row['data']); lost={}; owner=row['owner']
 def target(value,allowed,same_owner):
  try: old=backup_id(value)
  except ValueError: return None
  ref=records.get(old)
  if not ref or ref['module'] not in allowed or (same_owner and ref['owner']!=owner): return None
  return mapping.get(old)
 def relink(key,allowed,same_owner=True):
  value=data.get(key)
  if value in (None,''): return
  new=target(value,allowed,same_owner)
  if new is None:
   lost[key]=value;data[key]=None if key in ('client','reservation','parent') else ''
  else: data[key]=str(new) if isinstance(value,str) else new
 explicit=data.get('ID cliente CRM')
 relink('ID cliente CRM',('Clientes',))
 relink('ID reserva CRM',('Reservas',))
 relink('ID funil CRM',('Funil',))
 relink('ID arquivo CRM',('PDF pós-venda',))
 if explicit not in (None,'') and str(data.get('ID cliente original',''))==str(explicit) and data.get('ID cliente CRM'):
  data['ID cliente original']=str(data['ID cliente CRM'])
 if row['module']=='PDF pós-venda':
  relink('client',('Clientes',));relink('reservation',('Reservas',));relink('parent',('Pós-venda',))
  for k in ('client','reservation','parent'):
   if data.get(k) not in ('',None):data[k]=int(data[k])
 elif 'client' in data: relink('client',('Clientes',))
 if row['module']=='WhatsApp histórico': relink('ID contato',('Clientes','Leads'),False)
 if row['module']=='Histórico aniversário' and data.get('Tipo') in ('Cliente','Dependente'):
  value=data.get('Pessoa')
  if value not in (None,''):
   parts=str(value).split(':',1);new=target(parts[0],('Clientes',),False)
   if new is None: lost['Pessoa']=value;data['Pessoa']=''
   else: data['Pessoa']=str(new)+(':'+parts[1] if len(parts)>1 else '')
 if row['module']=='Documentos' and data.get('ID arquivo CRM'):
  data['Link']='/arquivos-integrados/'+str(data['ID arquivo CRM'])
 elif row['module']=='Documentos' and 'ID arquivo CRM' in lost:data['Link']=''
 if lost:
  previous=data.get('Vínculos originais do backup')
  data['Vínculos originais do backup']=dict(previous if isinstance(previous,dict) else {},**lost)
 return data,len(lost)

def backup_merge(c, source, team, records):
 # A conexão faz commit somente quando toda a restauração termina.
 current_source=backup_identity(c)
 c.execute('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE')
 c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
 c.execute('LOCK TABLE crm_backup_map IN SHARE ROW EXCLUSIVE MODE')
 current_users={r['name'] for r in c.execute('SELECT name FROM users')}
 created_users=0
 for name in sorted(team):
  if name not in current_users:
   salt=secrets.token_hex(16)
   # Jamais concede admin nem importa senhas. A senha aleatória não é divulgada.
   c.execute('INSERT INTO users(name,salt,pw,role) VALUES(%s,%s,%s,%s)',(name,salt,hashpw(secrets.token_urlsafe(48),salt),'commercial' if team[name]=='commercial' else 'agent'))
   if name in getattr(team,'permissions',{}):c.execute('UPDATE users SET permissions=%s WHERE name=%s',(team.permissions[name],name))
   created_users+=1
 existing={r['id']:dict(r) for r in c.execute('SELECT id,module,owner FROM records')}
 prior={r['source_id']:r['record_id'] for r in c.execute('SELECT source_id,record_id FROM crm_backup_map WHERE source=%s',(source,))}
 mapping={};new_ids=set();legacy_matches=set()
 def same(old,row,known=False): return old and old['module']==row['module'] and (known or old['owner']==row['owner'])
 # Registros da mesma origem já restaurados mantêm suas alterações atuais.
 for rid,row in records.items():
  mapped=prior.get(rid)
  if same(existing.get(mapped),row,True): mapping[rid]=mapped
  elif mapped is None and source==current_source and same(existing.get(rid),row,True): mapping[rid]=rid
  elif mapped is None and source.startswith('legacy:') and same(existing.get(rid),row):
   old=c.execute('SELECT data FROM records WHERE id=%s',(rid,)).fetchone()
   if json.loads(old['data'])==row['data']: mapping[rid]=rid;legacy_matches.add(rid)
 # Primeiro reserva todos os IDs originais livres, para manter referências antigas.
 for rid,row in records.items():
  if rid not in mapping and rid not in existing:
   c.execute('INSERT INTO records(id,module,data,owner) VALUES(%s,%s,%s,%s)',(rid,row['module'],'{}',row['owner']))
   mapping[rid]=rid;new_ids.add(rid);existing[rid]=row
 # Sincroniza a sequência após inserts explícitos. Depois, IDs conflitantes ganham um ID novo.
 if records:
  c.execute("SELECT setval(pg_get_serial_sequence('records','id'), GREATEST(COALESCE((SELECT MAX(id) FROM records),1),nextval(pg_get_serial_sequence('records','id'))),true)")
 def allocate(rid):
  row=records[rid]
  mapping[rid]=c.execute('INSERT INTO records(module,data,owner) VALUES(%s,%s,%s) RETURNING id',(row['module'],'{}',row['owner'])).fetchone()['id']
  new_ids.add(rid)
 for rid in records:
  if rid not in mapping: allocate(rid)
 # Um registro legado aparentemente idêntico pode apontar para outro ID restaurado.
 # Não reutilize esse registro quando a referência precisar mudar.
 while legacy_matches:
  invalid=[rid for rid in legacy_matches if backup_remap(records[rid],records,mapping)[0]!=records[rid]['data']]
  if not invalid: break
  for rid in invalid: legacy_matches.remove(rid);allocate(rid)
 lost=0
 for rid in new_ids:
  data,unresolved=backup_remap(records[rid],records,mapping);lost+=unresolved
  c.execute('UPDATE records SET data=%s WHERE id=%s',(backup_json(data),mapping[rid]))
 for rid,newid in mapping.items():
  c.execute('INSERT INTO crm_backup_map(source,source_id,record_id) VALUES(%s,%s,%s) ON CONFLICT(source,source_id) DO UPDATE SET record_id=EXCLUDED.record_id',(source,rid,newid))
 return len(new_ids),len(records)-len(new_ids),created_users,lost

@app.post('/backup/importar')
def restore_backup():
 if session.get('role')!='admin':abort(403)
 if request.form.get('confirm')!='1':
  flash('Confirme a restauração antes de importar.','error')
  return redirect(url_for('home',m='Backup do Sistema'))
 f=request.files.get('file')
 try:
  if not f: raise ValueError('Selecione um arquivo de backup.')
  source,team,records=backup_parse(f.stream.read(BACKUP_UPLOAD_LIMIT+1))
 except (ValueError,TypeError,UnicodeError,EOFError,OSError,RecursionError,zlib.error) as exc:
  # Evita mostrar nomes, conteúdo do arquivo ou detalhes internos em erros.
  messages=('O arquivo excede','Arquivo vazio','Versão de backup','Identificação de origem','Lista de usuários','Cadastro de usuário','O backup contém','Formato não reconhecido','Lista de registros','Registro inválido','Identificador inválido','Módulo inválido','Dados de registro','Um anexo','Selecione um arquivo')
  msg=str(exc) if str(exc).startswith(messages) else 'Arquivo inválido ou corrompido. Use um backup JSON ou JSON.GZ do CRM.'
  flash(msg+' Nenhum dado foi alterado.','error')
  return redirect(url_for('home',m='Backup do Sistema'))
 try:
  with db() as c: added,skipped,users_added,lost=backup_merge(c,source,team,records)
 except Exception as exc:
  app.logger.error('Importação do backup: %s',type(exc).__name__)
  flash('Não foi possível restaurar o backup. A importação foi cancelada integralmente. Nenhum registro atual foi substituído.','error')
  return redirect(url_for('home',m='Backup do Sistema'))
 msg=f'Backup restaurado: {added} registro(s) recuperado(s), {skipped} já existentes e preservados.'
 if users_added: msg+=f' {users_added} conta(s) recuperada(s): defina as senhas em Vendedores.'
 if lost: msg+=f' {lost} vínculo(s) sem registro correspondente no backup; as referências originais foram guardadas para conferência.'
 flash(msg,'success')
 return redirect(url_for('home',m='Backup do Sistema'))

@app.errorhandler(413)
def backup_too_large(error):
 if request.path=='/backup/importar' and session.get('role')=='admin':
  flash('Arquivo muito grande. O limite do backup enviado é 25 MB. Nenhum dado foi alterado.','error')
  return redirect(url_for('home',m='Backup do Sistema'))
 return 'Arquivo muito grande.',413

@app.get('/import-model')
def import_model():
 if session['role']!='admin':abort(403)
 m=request.args.get('module');
 if m not in modules:abort(400)
 out=io.StringIO();csv.writer(out,delimiter=';').writerow(modules[m].split(','))
 return Response('\ufeff'+out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=modelo.csv'})
def parse_import(raw,ext,m):
 fields=modules[m].split(',')
 def norm(v):return ''.join(c for c in unicodedata.normalize('NFKD',str(v).strip().lower()) if not unicodedata.combining(c))
 if ext=='.csv':
  s=raw.decode('utf-8-sig'); dialect=csv.Sniffer().sniff(s[:4096],delimiters=',;\t'); rows=list(csv.DictReader(io.StringIO(s),dialect=dialect))
 elif ext=='.json':rows=json.loads(raw)
 elif ext=='.xlsx':
  from openpyxl import load_workbook
  with zipfile.ZipFile(io.BytesIO(raw)) as z:
   if sum(i.file_size for i in z.infolist())>20*1024*1024:raise ValueError('Planilha descompactada muito grande.')
  w=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
  try:
   it=w.active.iter_rows(values_only=True); headers=next(it,()); rows=[]
   for i,r in enumerate(it):
    if i>=2000:raise ValueError('Limite de 2.000 linhas.')
    rows.append(dict(zip(headers,r)))
  finally:w.close()
 else:raise ValueError('Formato não aceito.')
 if not isinstance(rows,list) or len(rows)>2000:raise ValueError('Use uma lista de até 2.000 registros.')
 result=[]
 for i,r in enumerate(rows,2):
  if not isinstance(r,dict):raise ValueError(f'Registro {i} inválido.')
  if not any(v is not None and str(v).strip() for v in r.values()):continue
  d={norm(k):v for k,v in r.items()}; item={f:str(d.get(norm(f)) if d.get(norm(f)) is not None else '').strip() for f in fields}
  if not item[fields[0]]:raise ValueError(f'Registro {i}: campo {fields[0]} obrigatório.')
  if any(len(v)>10000 for v in item.values()):raise ValueError(f'Registro {i}: campo muito longo.')
  if 'Valor' in item and item['Valor']:
   v=item['Valor'].replace('R$','').strip();v=v.replace('.','').replace(',','.') if ',' in v else v
   n=Decimal(v)
   if not n.is_finite() or n<0 or n>Decimal('1000000000000'):raise ValueError(f'Registro {i}: valor inválido.')
   item['Valor']=format(n,'f')
  if m=='Clientes' and isinstance(d.get(norm('Dependentes vinculados')),list):
   item['Dependentes vinculados']=merge_companions([],d[norm('Dependentes vinculados')],item)
  result.append(item)
 if not result:raise ValueError('Nenhum registro encontrado.')
 return result
@app.post('/import-records')
def import_records():
 if session['role']!='admin':abort(403)
 m=request.form.get('module'); f=request.files.get('file')
 if m not in modules or not f:abort(400)
 try:items=parse_import(f.read(),os.path.splitext(f.filename or '')[1].lower(),m)
 except Exception:
  flash('Arquivo inválido. Confira o modelo, os campos obrigatórios, valores e limite de 2.000 linhas. Nenhum registro importado.','error');return redirect(url_for('home',m='Importar arquivos'))
 added=0
 with db() as c:
  c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
  seen={json.dumps(json.loads(r['data']),sort_keys=True,ensure_ascii=False) for r in c.execute('SELECT data FROM records WHERE module=%s',(m,))}
  for item in items:
   key=json.dumps(item,sort_keys=True,ensure_ascii=False)
   if key in seen:continue
   if m=='Clientes' and (not str(item.get('Nome') or '').strip() or customer_candidates(c,item)):continue
   if m=='Reservas' and item.get('Localizador') and any(crm_norm(json.loads(r['data']).get('Localizador'))==crm_norm(item['Localizador']) for r in c.execute("SELECT data FROM records WHERE module='Reservas'")):continue
   c.execute('INSERT INTO records(module,data,owner) VALUES(%s,%s,%s)',(m,json.dumps(item,ensure_ascii=False),session['user']));seen.add(key);added+=1
 flash(f'{added} registros importados; {len(items)-added} duplicados ignorados.')
 return redirect(url_for('home',m='Importar arquivos'))


@app.route('/captacao', methods=['GET','POST'])
def captacao():
 from datetime import datetime, timezone
 import re
 from urllib.parse import quote
 origins=['Instagram','Facebook','Google','WhatsApp','Site','Indicação','QR Code','Direto']
 origin=request.args.get('origem','Direto'); origin=origin if origin in origins else 'Direto'
 error=''
 if request.method=='POST':
  name=request.form.get('nome','').strip()[:120]; phone=re.sub(r'[^0-9]','',request.form.get('telefone',''))
  if len(phone) in (12,13) and phone.startswith('55'):phone=phone[2:]
  if not name or len(phone) not in (10,11) or request.form.get('consent')!='sim':error='Informe nome, WhatsApp com DDD e autorização de contato.'
  elif request.form.get('website'):abort(400)
  else:
   now=datetime.now(timezone.utc).isoformat(); dest=request.form.get('destino','').strip()[:160]; date=request.form.get('data','')[:10]; budget=request.form.get('orcamento','')[:80]
   score='Quente' if dest and date and budget not in ('','A definir') else ('Morno' if dest or date else 'Frio')
   d={'Nome':name,'WhatsApp':phone,'Destino':dest,'Tipo':request.form.get('tipo','')[:80],'Data da viagem':date,'Viajantes':request.form.get('viajantes','')[:20],'Orçamento':budget,'Origem':origin,'Classificação':score,'Etapa':'Novo','Próximo contato':'','Consentimento em':now,'Criado em':now}
   with db() as c:
    c.execute("SELECT pg_advisory_xact_lock(7219041)")
    rows=c.execute("SELECT data,owner FROM records WHERE module='Leads'").fetchall()
    def norm(v):
     v=re.sub(r'[^0-9]','',str(v));return v[2:] if len(v) in (12,13) and v.startswith('55') else v
    existing=any(norm(json.loads(r['data']).get('WhatsApp',''))==phone for r in rows)
    if not existing:
     team=c.execute("SELECT name FROM users WHERE role='agent' ORDER BY name").fetchall()
     owner=min((u['name'] for u in team),key=lambda n:sum(r['owner']==n for r in rows)) if team else 'admin'
     c.execute('INSERT INTO records(module,data,owner) VALUES(%s,%s,%s)',('Leads',json.dumps(d,ensure_ascii=False),owner))
   return render_template_string(LEAD_PUBLIC+'<article><h2>Solicitação recebida!</h2><p>Continue o atendimento pelo WhatsApp, se desejar.</p><a class="btn" href="{{link}}">Conversar com a agência</a></article></main>',link='https://wa.me/5511912970077?text='+quote('Olá! Gostaria de uma cotação para '+dest))
 return render_template_string(LEAD_PUBLIC+LEAD_FORM,error=error,origin=origin,csrf=session['csrf'])
LEAD_PUBLIC='<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Clube Turismo | Sua próxima viagem</title><style>body{margin:0;background:#eef4fa;color:#163759;font:16px system-ui}header{background:#0753a1;color:white;padding:25px;text-align:center;font-size:25px;font-weight:bold}main{max-width:650px;margin:auto;padding:20px}article,form{background:white;border-radius:16px;padding:24px}label{display:block;font-weight:600}input:not([type=checkbox]),select{width:100%;box-sizing:border-box;padding:12px;margin:7px 0 16px;border:1px solid #b7c8db;border-radius:8px}button,.btn{display:inline-block;background:#ffda42;color:#12375d;padding:15px;border:0;border-radius:8px;font-weight:bold;text-decoration:none}small{display:block;margin:12px 0}body{background:linear-gradient(135deg,#e7f1ff,#fff9e5);font-family:system-ui,sans-serif}main{box-sizing:border-box;border-radius:24px;max-width:95vw}header{border-radius:18px;background:linear-gradient(120deg,#0753a1,#12375d)}input,select,button,.btn{border-radius:12px}button,.btn{font-weight:700}article,form{border-radius:20px}</style><header>CLUBE TURISMO ✈</header><main>'
LEAD_FORM='<h1>Sua viagem dos sonhos começa aqui!</h1><p>Solicite sua cotação gratuita e personalizada.</p><form method="post"><input type="hidden" name="csrf" value="{{csrf}}"><p>{{error}}</p><label>Nome completo</label><input name="nome" required maxlength="120"><label>WhatsApp com DDD</label><input name="telefone" type="tel" required maxlength="24"><label>Destino</label><input name="destino" maxlength="160"><label>Tipo de viagem</label><select name="tipo">{% for x in [\'Ainda não decidi\',\'Pacotes nacionais\',\'Pacotes internacionais\',\'Cruzeiros\',\'Resorts All Inclusive\',\'Parques temáticos\'] %}<option>{{x}}</option>{% endfor %}</select><label>Previsão da viagem</label><input type="date" name="data"><label>Viajantes</label><input type="number" name="viajantes" min="1" max="100" value="2"><label>Orçamento total</label><select name="orcamento">{% for x in [\'A definir\',\'Até R$ 3.000\',\'R$ 3.000 a R$ 5.000\',\'R$ 5.000 a R$ 10.000\',\'R$ 10.000 a R$ 20.000\',\'Acima de R$ 20.000\'] %}<option>{{x}}</option>{% endfor %}</select><div hidden><input name="website" tabindex="-1" autocomplete="off"></div><label><input type="checkbox" name="consent" value="sim" required> Autorizo a agência a armazenar estes dados e entrar em contato para esta cotação.</label><small>Para solicitar correção ou exclusão dos dados, fale com a agência pelo WhatsApp (11) 91297-0077.</small><button>QUERO RECEBER MINHA COTAÇÃO</button></form></main></html>'
def lead_dashboard(records):
 from collections import Counter
 leads=[r for r in records if r['module']=='Leads']; stages=Counter(r['data'].get('Etapa','Novo') for r in leads); origins=Counter(r['data'].get('Origem','Direto') for r in leads)
 return page(LEAD_DASH,total=len(leads),stages=stages,origins=origins,conversion=round(100*stages.get('Fechado',0)/len(leads),1) if leads else 0,links=['Instagram','Facebook','Google','WhatsApp','Site','Indicação','QR Code'])
LEAD_DASH='<h2>Central de captação de leads</h2><article><a class="btn" href="/captacao" target="_blank" rel="noopener">Abrir formulário público</a> <a class="btn" href="/?m=Leads">Gerenciar leads</a></article><div class="grid"><article>Total<h2>{{total}}</h2></article><article>Novos<h2>{{stages.get(\'Novo\',0)}}</h2></article><article>Fechados<h2>{{stages.get(\'Fechado\',0)}}</h2></article><article>Conversão<h2>{{conversion}}%</h2></article></div>{% for title,counts in [(\'Funil por etapa\',stages),(\'Origem dos leads\',origins)] %}<article><h3>{{title}}</h3>{% for label,n in counts.items() %}<p>{{label}} — {{n}}</p><div style="background:#e1e9f2;border-radius:6px"><div style="background:#0753a1;height:20px;border-radius:6px;width:{{100*n/total if total else 0}}%"></div></div>{% else %}<p>Nenhum lead recebido ainda.</p>{% endfor %}</article>{% endfor %}<article><h3>Links de divulgação</h3>{% for x in links %}<label>{{x}}</label><input readonly value="{{url_for(\'captacao\',origem=x,_external=True)}}" onclick="this.select()">{% endfor %}<small>Use a etapa Fechado para registrar conversões. A classificação inicial é por regras, não IA generativa.</small></article>'

def whatsapp_marketing(records):
 import re
 from urllib.parse import quote
 message=request.args.get('mensagem','Olá, {nome}! Temos ofertas especiais de viagens na Clube Turismo. Quer receber uma cotação?')[:3000]
 campaign=request.args.get('campanha','Ofertas de viagens')[:120]
 q=request.args.get('destino','').strip().casefold()
 group=request.args.get('grupo','Todos')
 def phone(d):
  n=re.sub(r'[^0-9]','',str(d.get('WhatsApp','')))
  if len(n) in (10,11):n='55'+n
  return n if 12<=len(n)<=15 else ''
 contacts=[r for r in records if r['module'] in ('Clientes','Leads')]
 blocked={phone(r['data']) for r in contacts if str(r['data'].get('Autorização ofertas WhatsApp','')).strip().casefold() in ('não','nao','revogado','revogada')}
 seen=set(); eligible=[]
 for r in contacts:
  d=r['data']; n=phone(d)
  if not n or n in blocked or n in seen or str(d.get('Autorização ofertas WhatsApp','')).strip().casefold()!='sim':continue
  if group!='Todos' and r['module']!=group:continue
  if q and q not in str(d.get('Destino','')).casefold():continue
  seen.add(n); name=str(d.get('Nome','Cliente')); text=message.replace('{nome}',name).replace('{destino}',str(d.get('Destino','')))+'\n\nSe não quiser receber ofertas, responda SAIR.'
  eligible.append(dict(name=name,phone=n,dest=d.get('Destino',''),link='https://wa.me/'+n+'?text='+quote(text),id=r['id']))
 return page(WA_PAGE,contacts=eligible,total=len(contacts),message=message,campaign=campaign,q=q,group=group,history=[r for r in records if r['module']=='WhatsApp histórico' and r['owner']==session['user']][:100])
WA_PAGE='''<section class="wa-hero"><h2>WhatsApp Marketing</h2><p>Envio manual assistido: abra uma conversa por vez e confirme o envio no WhatsApp. Apenas contatos com autorização explícita para ofertas.</p></section><div class="grid"><article>Cadastros de clientes e leads<h2>{{total}}</h2></article><article>Contatos autorizados no filtro<h2>{{contacts|length}}</h2></article></div><article>Para habilitar um contato, edite o cadastro em Clientes ou Leads e preencha Autorização ofertas WhatsApp com Sim somente se houver consentimento. Use Não para descadastramento.</article><form method="get"><input type="hidden" name="m" value="WhatsApp"><label>Campanha</label><input name="campanha" value="{{campaign}}"><label>Público</label><select name="grupo">{% for g in ['Todos','Clientes','Leads'] %}<option {% if g==group %}selected{% endif %}>{{g}}</option>{% endfor %}</select><label>Destino de interesse</label><input name="destino" value="{{q}}"><label>Mensagem (use {nome} e {destino})</label><textarea name="mensagem" rows="8" maxlength="3000" required>{{message}}</textarea><button>Preparar campanha</button></form><div class="cg-grid">{% for c in contacts %}<article class="cg-card"><b>{{c.name}}</b> — {{c.phone}}<p>{{c.dest}}</p><a class="btn wa-open" href="{{c.link}}" target="_blank" rel="noopener noreferrer">Abrir WhatsApp</a>{% if can is not defined or (can('WhatsApp:enviar')) %}<form method="post" action="/wa-confirm"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="id" value="{{c.id}}"><input type="hidden" name="campanha" value="{{campaign}}"><button>Confirmar que enviei</button></form>{% endif %}</article>{% else %}<article>Nenhum contato autorizado neste filtro.</article>{% endfor %}</div><h3>Histórico de envios confirmados por você</h3>{% for r in history %}<article>{{r.data.get('Campanha')}} — {{r.data.get('Contato')}} — {{r.data.get('Data')}}</article>{% else %}<p>Nenhum envio confirmado.</p>{% endfor %}'''
@app.post('/wa-confirm')
def wa_confirm():
 from datetime import datetime, timezone
 i=request.form.get('id',type=int); campaign=request.form.get('campanha','')[:120]
 with db() as c:
  r=c.execute("SELECT data,owner FROM records WHERE id=%s AND module IN ('Clientes','Leads')",(i,)).fetchone()
  if not r or (session['role']!='admin' and r['owner']!=session['user']):abort(404)
  d=json.loads(r['data'])
  if str(d.get('Autorização ofertas WhatsApp','')).strip().casefold()!='sim':abort(403)
  c.execute('INSERT INTO records(module,data,owner) VALUES(%s,%s,%s)',('WhatsApp histórico',json.dumps({'Campanha':campaign,'Contato':d.get('Nome',''),'ID contato':i,'Data':datetime.now(timezone.utc).isoformat()},ensure_ascii=False),session['user']))
 return redirect(url_for('home',m='WhatsApp',campanha=campaign))


from datetime import datetime, date
from zoneinfo import ZoneInfo

def birthday_rows(records):
 today=datetime.now(ZoneInfo('America/Sao_Paulo')).date()
 with db() as c:
  team=c.execute("SELECT name,role FROM users WHERE role='agent' ORDER BY name").fetchall()
  profiles=c.execute("SELECT owner,data FROM records WHERE module='Perfil aniversário'").fetchall()
 profiles={r['owner']:json.loads(r['data']) for r in profiles}
 items=[(r['data'].get('Nome',''),r['data'].get('Nascimento',''),'Cliente',r['id'],r['data'].get('WhatsApp','')) for r in records if r['module']=='Clientes']
 items += [(dep.get('Nome',''),dep.get('Nascimento',''),'Dependente',str(r['id'])+':'+str(i),r['data'].get('WhatsApp','')) for r in records if r['module']=='Clientes' for i,dep in enumerate(r['data'].get('Dependentes vinculados',[]) or []) if isinstance(dep,dict)]
 items += [(r['name'],profiles.get(r['name'],{}).get('Nascimento',''),'Vendedor',r['name'],'') for r in team]
 out=[]
 for name,raw,kind,key,phone in items:
  d=None
  for fmt in ('%Y-%m-%d','%d/%m/%Y','%d/%m','%Y-%m-%dT%H:%M:%S'):
   try:d=datetime.strptime(str(raw).strip(),fmt);break
   except ValueError:pass
  days=None
  if d:
   def occurrence(y):
    try:return date(y,d.month,d.day)
    except ValueError:return date(y,2,28)
   nxt=occurrence(today.year)
   if nxt<today:nxt=occurrence(today.year+1)
   days=(nxt-today).days
  out.append(dict(name=name,kind=kind,key=key,days=days,birth=d.strftime('%d/%m') if d else 'Não informado',phone=''.join(x for x in str(phone) if x.isdigit())))
 return sorted(out,key=lambda x: x['days'] if x['days'] is not None else 999)

def birthday_panel(records):
 rows=birthday_rows(records)
 return '<article><h3>🎂 Aniversariantes</h3><p>Hoje: '+str(sum(r['days']==0 for r in rows))+' • Próximos 7 dias: '+str(sum(r['days'] is not None and r['days']<=7 for r in rows))+'</p><a href="/?m=Aniversários">Abrir central de aniversários</a></article>'

def birthday_page(records):
 return page(BIRTHDAY, birthdays=birthday_rows(records), history=[r['data'] for r in records if r['module']=='Histórico aniversário'])

@app.post('/birthday-profile')
def birthday_profile():
 raw=request.form.get('birth',''); datetime.strptime(raw,'%Y-%m-%d')
 with db() as c:
  c.execute("DELETE FROM records WHERE module='Perfil aniversário' AND owner=%s",(session['user'],))
  c.execute("INSERT INTO records(module,data,owner) VALUES(%s,%s,%s)",('Perfil aniversário',json.dumps({'Nascimento':raw}),session['user']))
 return redirect('/?m=Aniversários')

@app.post('/birthday-gift')
def birthday_gift():
 key=request.form.get('key','');kind=request.form.get('kind','');note=request.form.get('note','')[:500]
 with db() as c:
  if kind in ('Cliente','Dependente'):
   parent=key.split(':')[0]
   if not parent.isdigit():abort(400)
   r=c.execute("SELECT owner,data FROM records WHERE id=%s AND module='Clientes'",(int(parent),)).fetchone()
   if not r or (session['role']!='admin' and r['owner']!=session['user']):abort(403)
   if kind=='Dependente':
    parts=key.split(':');deps=json.loads(r['data']).get('Dependentes vinculados',[])
    if len(parts)!=2 or not parts[1].isdigit() or int(parts[1])>=len(deps):abort(400)
  elif kind=='Vendedor':
   if not c.execute("SELECT 1 FROM users WHERE name=%s AND role='agent'",(key,)).fetchone():abort(404)
  else:abort(400)
  c.execute("INSERT INTO records(module,data,owner) VALUES(%s,%s,%s)",('Histórico aniversário',json.dumps({'Pessoa':key,'Tipo':kind,'Presente':note,'Data':date.today().isoformat()}),session['user']))
 flash('Presente registrado.');return redirect('/?m=Aniversários')

BIRTHDAY='''<h2>🎂 Central de aniversários</h2>{% for msg in get_flashed_messages() %}<p>{{msg}}</p>{% endfor %}{% if session.role!='commercial' %}<article>{% if can is not defined or (can('Aniversários:editar')) %}<form method="post" action="/birthday-profile"><input type="hidden" name="csrf" value="{{session.csrf}}"><label>Minha data de nascimento</label><input type="date" name="birth" required><button>Salvar</button></form>{% endif %}</article>{% endif %}<div class="cg-grid">{% for b in birthdays %}<article class="cg-card"><b>{{b.name}} — {{b.kind}}</b><p>{{b.birth}} • {% if b.days is not none %}{{b.days}} dias{% else %}Cadastro sem nascimento{% endif %}</p>{% if b.phone %}<a target="_blank" rel="noopener" href="https://wa.me/{{b.phone if b.phone.startswith('55') else '55'+b.phone}}?text=Feliz%20anivers%C3%A1rio%21%20Clube%20Turismo">Felicitar no WhatsApp</a>{% endif %}{% if session.role!='commercial' %}{% if can is not defined or (can('Aniversários:editar')) %}<form method="post" action="/birthday-gift"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="key" value="{{b.key}}"><input type="hidden" name="kind" value="{{b.kind}}"><input name="note" placeholder="Presente ou felicitação entregue" required><button>Registrar</button></form>{% endif %}{% endif %}</article>{% endfor %}</div><h3>Histórico de presentes</h3>{% for h in history %}<article>{{h.Data}} • {{h.Tipo}} #{{h.Pessoa}} • {{h.Presente}}</article>{% endfor %}'''

WORLD='<style>.worldhero{background:linear-gradient(120deg,#0753a1,#12375d);color:white;border-radius:22px;padding:24px;margin-bottom:18px}.worldhero input{color:#18334f}.worldhero img{width:100%;max-height:300px;object-fit:cover;border-radius:16px}.worldgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px}.worldgrid div{background:#ffffff20;padding:12px;border-radius:12px}.worldhero a{color:#ffdc43}.worldhero h2{margin:0 0 10px}.worldhero button{background:#ffdc43;color:#12375d}article{border-radius:16px!important}</style><section class="worldhero"><h2>🌎 Clube Turismo pelo Mundo</h2><p>Olá, {{session.user}}!</p><h2 id="localclock"></h2><p id="localdate"></p><p id="localweather">Consultando clima de Mogi das Cruzes…</p><form id="worldsearch"><input id="worldquery" placeholder="Digite uma cidade ou país" required><button>Pesquisar destino</button></form><div id="worldchoices"></div><h2 id="worldname"></h2><img id="worldphoto" hidden alt="Fotografia do destino"><a id="worldcredit" target="_blank" rel="noopener"></a><h2 id="worldclock"></h2><p id="worldweather"></p><div class="worldgrid" id="worldgrid"></div><small>Clima: Open-Meteo • Fotos: Wikipedia, quando disponíveis.</small></section><script>\n(()=>{const $=id=>document.getElementById(id);let selected=null;const cities=[[\'São Paulo\',\'America/Sao_Paulo\',-23.55,-46.63],[\'Orlando\',\'America/New_York\',28.54,-81.38],[\'Lisboa\',\'Europe/Lisbon\',38.72,-9.14],[\'Paris\',\'Europe/Paris\',48.86,2.35],[\'Dubai\',\'Asia/Dubai\',25.2,55.27],[\'Tóquio\',\'Asia/Tokyo\',35.68,139.69],[\'Seul\',\'Asia/Seoul\',37.57,126.98],[\'Buenos Aires\',\'America/Argentina/Buenos_Aires\',-34.6,-58.38],[\'Cartagena\',\'America/Bogota\',10.39,-75.48]];const clock=tz=>new Date().toLocaleTimeString(\'pt-BR\',{timeZone:tz});const dt=tz=>new Date().toLocaleDateString(\'pt-BR\',{timeZone:tz,dateStyle:\'full\'});const cards=cities.map(c=>{let d=document.createElement(\'div\'),n=document.createElement(\'b\'),t=document.createElement(\'p\'),w=document.createElement(\'span\');n.textContent=c[0];d.append(n,t,w);$(\'worldgrid\').append(d);return {c,t,w}});function tick(){$(\'localclock\').textContent=clock(\'America/Sao_Paulo\');$(\'localdate\').textContent=dt(\'America/Sao_Paulo\');cards.forEach(x=>x.t.textContent=clock(x.c[1]));if(selected)$(\'worldclock\').textContent=clock(selected.timezone)+\' • \'+dt(selected.timezone)}tick();setInterval(tick,1000);async function weather(lat,lon){let r=await fetch(\'https://api.open-meteo.com/v1/forecast?latitude=\'+lat+\'&longitude=\'+lon+\'&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m&daily=temperature_2m_max,temperature_2m_min&timezone=auto\');if(!r.ok)throw Error();return await r.json()}async function refresh(){try{let w=await weather(-23.52,-46.19);$(\'localweather\').textContent=\'Mogi das Cruzes • \'+w.current.temperature_2m+\'°C\'}catch{$(\'localweather\').textContent=\'Clima indisponível\'}for(const x of cards){try{let w=await weather(x.c[2],x.c[3]);x.w.textContent=w.current.temperature_2m+\'°C\'}catch{x.w.textContent=\'Clima indisponível\'}}if(selected)updateWeather(selected)}async function updateWeather(c){try{let w=await weather(c.latitude,c.longitude);if(selected!==c)return;$(\'worldweather\').textContent=w.current.temperature_2m+\'°C • Sensação \'+w.current.apparent_temperature+\'°C • Umidade \'+w.current.relative_humidity_2m+\'% • Vento \'+w.current.wind_speed_10m+\' km/h • Próximos dias: \'+w.daily.time.map((d,i)=>d.slice(5)+\': \'+w.daily.temperature_2m_min[i]+\'–\'+w.daily.temperature_2m_max[i]+\'°C\').join(\' | \')}catch{if(selected===c)$(\'worldweather\').textContent=\'Clima indisponível\'}}async function choose(c){selected=c;$(\'worldname\').textContent=c.name+\', \'+(c.country||\'\');$(\'worldphoto\').hidden=true;$(\'worldcredit\').textContent=\'\';tick();updateWeather(c);for(const lang of [\'pt\',\'en\']){try{let r=await fetch(\'https://\'+lang+\'.wikipedia.org/api/rest_v1/page/summary/\'+encodeURIComponent(c.name));let p=await r.json();if(selected!==c)return;if(p.type===\'standard\'&&p.thumbnail&&p.content_urls){$(\'worldphoto\').src=(p.originalimage||p.thumbnail).source;$(\'worldphoto\').hidden=false;$(\'worldcredit\').href=p.content_urls.desktop.page;$(\'worldcredit\').textContent=\'Fonte e créditos da imagem: Wikipedia\';break}}catch{}}} $(\'worldsearch\').addEventListener(\'submit\',async e=>{e.preventDefault();let box=$(\'worldchoices\');box.textContent=\'Pesquisando…\';try{let r=await fetch(\'https://geocoding-api.open-meteo.com/v1/search?name=\'+encodeURIComponent($(\'worldquery\').value)+\'&count=8&language=pt&format=json\');let j=await r.json();box.textContent=\'\';for(const c of j.results||[]){let b=document.createElement(\'button\');b.type=\'button\';b.textContent=[c.name,c.admin1,c.country].filter(Boolean).join(\', \');b.onclick=()=>choose(c);box.append(b)}if(!j.results?.length)box.textContent=\'Cidade não encontrada. Tente a capital ou outra cidade.\';else if(j.results.length===1)choose(j.results[0])}catch{box.textContent=\'Pesquisa indisponível\'}});refresh();setInterval(refresh,900000)})();</script>'


# Importação de confirmações Infotera com conferência explícita.
# Services are kept as structured data. No item is assumed to be contracted
# merely because it is mentioned in a generic description or optional offer.
# Structured service cards: no extra database columns/tables are necessary.
# Each actual voucher item has its own fields; missing values stay blank.
SERVICE_EXTRA_FIELDS=(
 ('horario','Horário de início / saída','time'),
 ('horario_fim','Horário de término / retorno','time'),
 ('ponto_encontro','Ponto de encontro / embarque','text'),
 ('fornecedor','Fornecedor / prestador','text'),
 ('contato','Contato do prestador','text'),
 ('duracao','Duração','text'),
 ('participantes','Participantes / quantidade','text'),
 ('valor','Valor do serviço (se informado)','text'),
 ('pacote','Pacote vinculado','text'),('data_pacote','Data indicada para o pacote','date'),
 ('janela_horario','Intervalo de horários (conforme voucher)','text'),('situacao_servico','Data / situação a confirmar','text'),
 ('tipo_atendimento','Modalidade (regular ou privativo)','text'),('cobertura','Limite de cobertura (não é preço)','text'),
 ('apolice','Número da apólice','text'),('plano','Plano / categoria','text'),('vigencia_fim','Fim da vigência','date'),('origem_servico','Origem do traslado','text'),('destino_servico','Destino do traslado','text'),('emergencia','Telefone de emergência','text'),
)
SERVICE_CATEGORIES=('Hospedagem','Aéreo','Traslado','Passeio','Ingresso','Seguro viagem','Proteção de cancelamento','Aluguel de carro','Cruzeiro','Serviço adicional','Outros serviços')
def service_category(text):
 import re
 n=crm_norm(text)
 for pat,label in [(r'\b(aereo|voo|voos|passagem aerea)\b','Aéreo'),(r'\b(passeios?|excursoes?|excursao|tour|tours|city tour|boat trip|sightseeing|atividade|atividades|experiencia|experiencias|visita guiada)\b','Passeio'),(r'\b(transfer|transfers|traslado|traslados|translado|translados|shuttle)\b','Traslado'),(r'\b(ingresso|ingressos|ticket|tickets|admission)\b','Ingresso'),(r'\b(seguro|assistencia viagem|protecao|cobertura)\b','Seguro viagem'),(r'\b(aluguel|locacao|locadora|carro)\b','Aluguel de carro'),(r'\b(cruzeiro|cabine|navio)\b','Cruzeiro'),(r'\b(hospedagem|hotel|resort|pousada|apartamento)\b','Hospedagem')]:
  if re.search(pat,n):return label
 return 'Serviço adicional'
def service_date(value):
 value=str(value or '').strip()
 for fmt in ('%Y-%m-%d','%d/%m/%Y','%d-%m-%Y'):
  try:return datetime.strptime(value[:10],fmt).date().isoformat()
  except ValueError:pass
 return ''
def normalize_service(item):
 if isinstance(item,str):item={'nome':item}
 if not isinstance(item,dict):return None
 name=str(item.get('nome') or item.get('Nome') or item.get('descricao') or item.get('Descrição') or '').strip()[:500]
 if not name:return None
 result={'nome':name,'categoria':str(item.get('categoria') or service_category(name))[:80],'data':service_date(item.get('data')),'localizador':str(item.get('localizador') or '').strip()[:100],'detalhes':str(item.get('detalhes') or item.get('observacoes') or '').strip()[:4000]}
 for key,_,kind in SERVICE_EXTRA_FIELDS:
  value=str(item.get(key) or '').strip()[:500]
  result[key]=voucher_unique(voucher_time_parts(value)) if kind=='time' and value else service_date(value) if kind=='date' else value
 return result
def merge_services(old,new):
 result=[]
 for raw in list(old or [])+list(new or []):
  item=normalize_service(raw)
  if not item:continue
  name=crm_norm(item['nome'])
  # Preserve distinct visits of the same attraction on different dates or times.
  # A supplier may reuse the locator for a package, so a locator alone is not enough.
  matches=[x for x in result if (crm_norm(x['nome'])==name or (x['localizador'] and item['localizador'] and crm_norm(x['localizador'])==crm_norm(item['localizador']) and (crm_norm(x['nome']).startswith(name+' ') or name.startswith(crm_norm(x['nome'])+' ')))) and all(not x[k] or not item[k] or crm_norm(x[k])==crm_norm(item[k]) for k in ('data','localizador','horario','horario_fim'))]
  if len(matches)==1:
   prior=matches[0]
   if len(item['nome'])>len(prior['nome']) and name.startswith(crm_norm(prior['nome'])+' '):prior['nome']=item['nome']
   for key in ('data','localizador','categoria')+tuple(k for k,_,_ in SERVICE_EXTRA_FIELDS):
    if item[key] and (not prior[key] or (key=='categoria' and prior[key]=='Serviço adicional')):prior[key]=item[key]
   if item['detalhes'] and item['detalhes'] not in prior['detalhes']:
    prior['detalhes']=(prior['detalhes']+'\n'+item['detalhes']).strip()[:4000]
  elif not matches and item not in result:result.append(item)
 return result[:100]

def service_voucher_date(raw,ida='',volta=''):
 import re
 dates=voucher_date_parts(raw)
 if len(set(dates))==1:return dates[0]
 if dates:return ''
 # A short date may use the trip's year only if exactly one date fits the
 # documented trip interval. Otherwise it remains blank for review.
 m=re.fullmatch(r'\s*(\d{1,2})\s*(?:de\s+)?([A-Za-zÀ-ÿ]{3,12})\s*',str(raw or ''),re.I)
 start=passenger_date(ida);end=passenger_date(volta)
 if not (m and start and end):return ''
 try:
  a=date.fromisoformat(start);b=date.fromisoformat(end)
  if a>b or b.year-a.year>2:return ''
  options=[voucher_date(f'{m[1]} {m[2]} {y}') for y in range(a.year,b.year+1)]
  return voucher_unique([x for x in options if x and start<=x<=end])
 except ValueError:return ''

SERVICE_VALUE_ALIASES={
 'data':r'data (?:de utiliza[cç][aã]o|do servi[cç]o|do passeio|da excurs[aã]o|da atividade|do traslado|do transfer|de realiza[cç][aã]o)|utiliza[cç][aã]o|service date|tour date|data',
 'horario_fim':r'hor[aá]rio (?:de t[eé]rmino|de retorno|de chegada|de volta|final)|retorno|t[eé]rmino|end time',
 'horario':r'hor[aá]rio (?:de in[ií]cio|de sa[ií]da|de embarque|do passeio|de busca|de coleta)|hor[aá]rio|hora de sa[ií]da|in[ií]cio|sa[ií]da|pick[ -]?up time|start time',
 'ponto_encontro':r'ponto (?:de encontro|de embarque|de partida|de sa[ií]da)|local (?:de encontro|de embarque|de partida|de sa[ií]da)|meeting point|pick[ -]?up(?: location)?|embarque',
 'fornecedor':r'fornecedor(?: do servi[cç]o)?|prestador(?: do servi[cç]o)?|receptivo|empresa respons[aá]vel|operador local|supplier|provider',
 'contato':r'telefone(?: do fornecedor| do prestador)?|contato(?: do fornecedor| do prestador)?|whatsapp|phone',
 'duracao':r'dura[cç][aã]o|duration',
 'participantes':r'participantes|passageiros|pessoas|quantidade|viajantes|pax|guests',
 'valor':r'valor(?: do servi[cç]o| do passeio| total do servi[cç]o)?|pre[cç]o(?: do servi[cç]o)?|service price',
 'localizador':r'localizador(?: do servi[cç]o| do passeio)?|c[oó]digo(?: do servi[cç]o| da reserva)?|n[uú]mero do voucher|voucher number|booking reference',
 'apolice':r'ap[oó]lice|n[uú]mero da ap[oó]lice|policy number',
 'plano':r'plano(?: do seguro)?|categoria do seguro',
 'cobertura':r'cobertura(?: total| do seguro)?|limite de cobertura',
 'vigencia_fim':r'fim da vig[eê]ncia|vig[eê]ncia final|validade do seguro',
 'origem_servico':r'origem|local de retirada',
 'destino_servico':r'destino|local de entrega',
 'emergencia':r'emerg[eê]ncia|telefone de emerg[eê]ncia',
 'nome':r'nome(?: do servi[cç]o| do passeio| da atividade)?|produto|atividade|descri[cç][aã]o do servi[cç]o|service name|tour name',
}
def service_voucher_metadata(lines,ida='',volta=''):
 import re
 out={};labels='|'.join('(?:'+x+')' for x in SERVICE_VALUE_ALIASES.values())
 rx=re.compile(r'(?:^|[|;]|\s{2,}|\s+)(?P<label>'+labels+r')\s*[:=]\s*',re.I)
 for i,line in enumerate(lines):
  matches=list(rx.finditer(line))
  for j,m in enumerate(matches):
   key=next((k for k,pat in SERVICE_VALUE_ALIASES.items() if re.fullmatch(pat,m['label'],re.I)),None)
   if not key:continue
   value=line[m.end():matches[j+1].start() if j+1<len(matches) else len(line)].strip(' |;')
   if not value and j==len(matches)-1 and i+1<len(lines) and not rx.match(lines[i+1]):value=lines[i+1].strip()
   if key in ('data','vigencia_fim'):value=service_voucher_date(value,ida,volta)
   elif key in ('horario','horario_fim'):value=voucher_unique(voucher_time_parts(value))
   if value and key not in out:out[key]=value[:500]
  if not out.get('fornecedor') and re.fullmatch(r'Fornecedor|Receptivo|Supplier|Provider',line,re.I) and i+2<len(lines) and re.search(r'\bNome\b.*\bTelefone\b',lines[i+1],re.I):
   row=lines[i+2];m=re.search(r'\(\+?\d{1,4}\)\s*[\d\s-]{6,}|\+\d[\d\s-]{7,}',row)
   if m:
    out['fornecedor']=row[:m.start()].strip()[:200];out.setdefault('contato',m[0].strip()[:100])
   elif row and len(row)<100 and not re.match(r'^(?:Descri[cç][aã]o|Caracter[ií]sticas|Data|Hor[aá]rio|Contato)\s*:',row,re.I):out['fornecedor']=row[:100]
  if not out.get('duracao'):
   m=re.fullmatch(r'(\d+(?:[.,]\d+)?\s*(?:horas?|h|minutos?|dias?)(?:\s*\(aproximadamente\))?|dia todo|meio dia)',line,re.I)
   if m:out['duracao']=m[1]
 return out

def extract_service_sections(text,ida='',volta=''):
 """Extract individual booked service blocks and labelled service tables.
 Do not convert promotional suggestions or policy text into contracted items."""
 import re
 text=unicodedata.normalize('NFKC',re.sub(r'[\ue000-\uf8ff]','',str(text or ''))).replace('\r','')
 lines=[x.strip() for x in text.splitlines()]
 specific=r'(?:Passeios?|Excurs[aã]o|Excurs[oõ]es|City tour|Tour(?:s)?|Atividade(?:s)?|Experi[eê]ncia(?:s)?|Transfer(?:s)?|Traslado(?:s)?|Translado(?:s)?|Ingresso(?:s)?|Seguro(?: viagem| de viagem)?|Assist[eê]ncia viagem|Prote[cç][aã]o de cancelamento|Aluguel de carro|Loca[cç][aã]o de ve[ií]culo|Cruzeiro)'
 general=r'(?:Outros servi[cç]os|Pacote de servi[cç]os|Servi[cç]os contratados|Servi[cç]os inclu[ií]dos|Servi[cç]os reservados|Servi[cç]os|Servi[cç]o)'
 head=re.compile(r'^(?P<label>'+general+'|'+specific+r')(?:\s*(?:n[º°.]\s*)?\d{1,2})?\s*(?:(?:Localizador|C[oó]digo|Voucher)\s*[:#]\s*(?P<loc>[^|]+)|[:|–-]\s*(?P<title>.+)|(?P<plain>\s+.+))?$',re.I)
 stop=re.compile(r'^(?:Hospedagem|Hotel|A[ée]reo|Voos?|H[oó]spedes|Passageiros|Dados dos passageiros|Dados da reserva|Resumo da viagem|Valor total(?: da reserva)?|Forma de pagamento|Pol[ií]tica de cancelamento|Observa[cç][õo]es gerais|Termos e condi[cç][õo]es|Informa[cç][õo]es gerais|Servi[cç]os opcionais|Passeios opcionais|Sugest[õo]es de passeios|N[aã]o inclu[ií]dos|Powered by)\b',re.I)
 excluded=re.compile(r'\b(?:opciona(?:l|is)|n[aã]o (?:contratad[oa]s?|inclu[ií]d[oa]s?|inclus[oa]s?)|sugest[ãa]o|a contratar|a confirmar disponibilidade|sob consulta|optional|not included)\b',re.I)
 fields='|'.join('(?:'+v+')' for v in SERVICE_VALUE_ALIASES.values())
 field_start=re.compile(r'^(?:'+fields+r')\s*(?:[:=]|$)',re.I)
 active=None;out=[];section=None;policy=False;columns=None
 def flush():
  nonlocal active
  if not active:return
  raw=active;active=None
  meta=service_voucher_metadata(raw['lines'],ida,volta)
  title=raw.get('nome') or meta.pop('nome','')
  if not title:return
  title=' '.join(title.split())[:500]
  if excluded.search(title) or re.match(r'^(?:'+fields+r')\s*:',title,re.I):return
  heading=raw['heading'];cat=service_category(heading)
  if cat=='Serviço adicional':cat=service_category(title)
  loc=raw.get('localizador') or meta.pop('localizador','')
  if not title or (crm_norm(title)==crm_norm(heading) and not loc and not meta.get('data')):return
  if not raw.get('nome') and not loc and not meta and crm_norm(heading) in ('servico','servicos','servicos contratados'):return
  out.append(dict(meta,nome=title,categoria=cat,localizador=loc,detalhes='\n'.join(raw['lines'])[:4000]))
 def start(heading,name='',loc=''):
  nonlocal active
  flush();active={'heading':heading,'nome':name,'localizador':loc,'lines':[],'title_open':not name}
 for line in lines:
  if not line:continue
  # Explicit headings for tables, e.g. Serviço | Data | Horário | Fornecedor.
  parts=[x.strip() for x in re.split(r'\s*\|\s*|\t+|\s{2,}|\s*;\s*',line)]
  mapped=[]
  for part in parts:
   if re.fullmatch(r'(?:servi[cç]o|passeio|excurs[aã]o|atividade|produto|nome(?: do servi[cç]o)?|descri[cç][aã]o|tour|service)',part,re.I):mapped.append('nome')
   else:mapped.append(next((k for k,pat in SERVICE_VALUE_ALIASES.items() if re.fullmatch(pat,part,re.I)),None))
  if 'nome' in mapped and any(k in ('data','horario','fornecedor','localizador') for k in mapped):
   flush();columns=mapped;section=section or 'Serviços contratados';policy=False;continue
  if columns:
   if len(parts)==len(columns) and not stop.match(line):
    row={k:v for k,v in zip(columns,parts) if k and v}
    if row.get('nome') and not excluded.search(row['nome']):
     row['categoria']=service_category(row['nome']);row['data']=service_voucher_date(row.get('data',''),ida,volta)
     out.append(row);continue
   columns=None
  if (stop.match(line) and not (active and field_start.match(line) and re.match(r'^(?:Passageiros|Participantes)\s*:',line,re.I))) or re.match(r'^(?:cancelamento|condi[cç][õo]es|aten[cç][aã]o|importante|observa[cç][õo]es sobre a reserva)\s*:',line,re.I):
   flush();section=None;policy=True;continue
  m=head.fullmatch(line)
  if m:
   heading=m['label'];title=(m['title'] or m['plain'] or '').strip();loc=(m['loc'] or '').strip()
   # Never treat an optional product as a contracted service.
   if excluded.search(line):flush();section=None;policy=True;continue
   bare=not title and not loc
   # A two-line product title or itinerary inside a locator-scoped package
   # is not another independently reserved service.
   if active and active.get('localizador') and not loc and not m['title']:
    if active['title_open'] and not bare:
     active['nome']=(active.get('nome','')+' '+line).strip()
     if len(active['nome'])>=220:active['title_open']=False
     continue
    if active.get('lines') or active.get('nome'):
     active['title_open']=False;active['lines'].append(line);continue
   if active and any(re.match(r'^(?:Descri[cç][aã]o|Caracter[ií]sticas|Roteiro|Itiner[aá]rio|Programa)\s*:?',x,re.I) for x in active.get('lines',[])) and m['plain'] and not loc:
    active['lines'].append(line);continue
   if re.fullmatch(general,heading,re.I) and bare:
    flush();section=heading;policy=False;continue
   if bare and re.fullmatch(specific,heading,re.I):
    start(heading);section=heading;policy=False;continue
   # An item appearing in policy prose needs a locator or explicit label,
   # not merely "passeio..." at the start of a sentence.
   if policy and not loc and not m['title']:continue
   if title and re.match(r'^(?:inclui|inclu[íi]do|pode|podem|ser[aá]|s[aã]o|n[aã]o|deve|dever[aá]|est[aá]|consulte|disponibilidade|sujeito)\b',title,re.I):continue
   if title and len(title)>220:continue
   if m['plain'] and not section and not loc and not re.fullmatch(specific,heading,re.I):continue
   if m['plain'] and service_category(heading) in ('Passeio','Traslado') and not title.lower().startswith(heading.lower()):title=heading+' '+title
   start(heading,title,loc);section=heading;policy=False;continue
  if policy:continue
  if active:
   if active['title_open'] and not field_start.match(line) and not re.match(r'^(?:Fornecedor|Caracter[ií]sticas|Descri[cç][aã]o|Nome Telefone|Telefone|Aten[cç][aã]o|Contato|Observa[cç][õo]es)\b',line,re.I) and not excluded.search(line):
    if active.get('nome'):active['nome']+=' '+line
    else:active['nome']=line
    if len(active['nome'])>=220:active['title_open']=False
   else:
    active['title_open']=False;active['lines'].append(line)
   continue
  if section and not field_start.match(line) and not re.match(r'^(?:Fornecedor|Caracter[ií]sticas|Descri[cç][aã]o|Nome Telefone|Telefone|Contato|Observa[cç][õo]es|Total|CNPJ|CPF|Endere[cç]o)\b',line,re.I) and not excluded.search(line):
   # Under an explicit services heading a name-only bullet is a separate item.
   title=re.sub(r'^(?:[•●*–-]|\d+[.)])\s*','',line)
   if 2<=len(title) and len(title)<=180:start(section,title)
 flush()
 return merge_services([],out)

def service_confirmation_rows(form):
 """Read matching dynamic rows. A cached older preview without extra fields
 still works; inconsistent row arrays never shift one tour's data to another."""
 names=form.getlist('service_name')
 fixed={'categoria':form.getlist('service_category'),'data':form.getlist('service_date'),'localizador':form.getlist('service_locator'),'detalhes':form.getlist('service_details')}
 if len(names)>100 or any(len(v)!=len(names) for v in fixed.values()):raise ValueError('Lista de serviços inválida.')
 for key,_,_ in SERVICE_EXTRA_FIELDS:
  values=form.getlist('service_'+key)
  if values and len(values)!=len(names):raise ValueError('Lista de serviços inválida.')
  fixed[key]=values or ['']*len(names)
 return merge_services([], [dict(nome=name,**{k:vals[i] for k,vals in fixed.items()}) for i,name in enumerate(names) if name.strip()])

def booking_source_text(raw):
 import pdfplumber
 with pdfplumber.open(io.BytesIO(raw)) as pdf:
  if len(pdf.pages)>30:raise ValueError('Limite de 30 páginas.')
  extracted='\n'.join(p.extract_text() or '' for p in pdf.pages)
  table_text=passenger_pdf_tables(pdf)
  return (extracted[:60000]+'\n'+table_text) if table_text else extracted[:60000]

# A booking stores one structured record for each traveler. Travel-specific
# information remains attached to the booking rather than becoming permanent
# personal profile data. Never copy a group document or ticket to every traveler.
PASSENGER_PERSONAL_FIELDS=(
 ('Nome','Nome completo','text'),('Nascimento','Data de nascimento','date'),
 ('Idade','Idade','text'),('Tipo de passageiro','Categoria (adulto, criança, bebê)','text'),
 ('Parentesco','Parentesco com o titular','text'),('Nacionalidade','Nacionalidade','text'),
 ('CPF','CPF','text'),('RG','RG / identidade','text'),('Passaporte','Passaporte','text'),
 ('Validade do passaporte','Validade do passaporte','date'),
 ('E-mail','E-mail individual','text'),('WhatsApp','Telefone individual','text'),
)
PASSENGER_TRIP_FIELDS=(
 ('Bilhete aéreo','Número do bilhete aéreo','text'),('Localizador individual','Localizador individual','text'),
 ('Assento','Assento / trecho','text'),('Bagagem','Bagagem individual','text'),
 ('Quarto individual','Quarto ou cabine','text'),('Voucher individual','Voucher individual','text'),
 ('Serviços individuais','Serviços especificamente atribuídos a este passageiro','textarea'),
 ('Observações do passageiro','Observações deste passageiro','textarea'),
)
PASSENGER_FIELDS=PASSENGER_PERSONAL_FIELDS+PASSENGER_TRIP_FIELDS
PASSENGER_PROFILE_KEYS={key for key,_,_ in PASSENGER_PERSONAL_FIELDS}
PASSENGER_VISIBLE_FIELDS=[key for key,_,_ in PASSENGER_FIELDS if key!='Nome']
PASSENGER_ALIASES={
 'Nascimento':r'data de nascimento|nascimento|data nascimento|birth date|date of birth|dob',
 'Idade':r'idade|age',
 'Tipo de passageiro':r'tipo de passageiro|categoria do passageiro|tipo de viajante|passenger type',
 'Parentesco':r'parentesco|relação com o titular',
 'Nacionalidade':r'nacionalidade|nationality',
 'CPF':r'cpf',
 'RG':r'rg|identidade|n[úu]mero do rg',
 'Passaporte':r'n[úu]mero (?:do )?passaporte|passaporte|passport(?: number)?',
 'Validade do passaporte':r'validade (?:do )?passaporte|vencimento (?:do )?passaporte|passport expir(?:y|ation)(?: date)?',
 'E-mail':r'e-?mail(?: individual)?',
 'WhatsApp':r'telefone(?: individual)?|whatsapp(?: individual)?|celular',
 'Bilhete aéreo':r'bilhete a[ée]reo|n[úu]mero do bilhete|e-?ticket(?: number)?|ticket number',
 'Localizador individual':r'localizador individual|localizador do passageiro|pnr individual',
 'Assento':r'assento(?: individual)?|seat',
 'Bagagem':r'bagagem(?: individual)?|franquia de bagagem',
 'Quarto individual':r'quarto individual|quarto do passageiro|cabine individual',
 'Voucher individual':r'voucher individual|voucher do passageiro',
 'Valor individual':r'valor individual|valor por passageiro|tarifa individual|valor do passageiro',
 'Categoria tarifária':r'categoria tarifária|classe tarifária individual|classe do passageiro',
 'Serviços individuais':r'servi[cç]os? individua(?:l|is)|servi[cç]os? do passageiro',
 'Observações do passageiro':r'observa[cç][oõ]es do passageiro|observa[cç][aã]o individual',
}
def passenger_date(value):
 value=str(value or '').strip()
 for fmt in ('%Y-%m-%d','%d/%m/%Y','%d-%m-%Y'):
  try:return datetime.strptime(value[:10],fmt).date().isoformat()
  except ValueError:pass
 return ''

def passenger_value(key,value):
 import re
 value=str(value or '').strip()
 if not value:return ''
 if key in ('Nascimento','Validade do passaporte'):return passenger_date(value)
 if key=='CPF':
  # Require the complete number on the labelled passenger row; do not infer it.
  n=re.sub(r'\D','',value)
  return n if len(n)==11 else ''
 if key=='Idade':
  m=re.fullmatch(r'(\d{1,3})(?:\s*anos?)?',value,re.I)
  return m[1] if m and 0<=int(m[1])<=125 else ''
 if key=='Nome':return ' '.join(value.split())[:200]
 return value[:2000 if key in ('Serviços individuais','Observações do passageiro') else 200]

def passenger_profile(person):
 return {k:v for k,v in person.items() if k in PASSENGER_PROFILE_KEYS and v not in ('',None)}

def passenger_field_map():
 import re
 return {k:re.compile(r'^(?:'+a+r')$',re.I) for k,a in PASSENGER_ALIASES.items()}

def passenger_pdf_tables(pdf):
 import re
 labels=passenger_field_map();out=[]
 for pg in pdf.pages[:30]:
  try:tables=pg.extract_tables() or []
  except Exception:continue
  for table in tables[:20]:
   if not isinstance(table,list):continue
   for header_index,row in enumerate(table[:5]):
    if not isinstance(row,list):continue
    cells=[' '.join(str(v or '').split()) for v in row]
    # Do not treat a provider's contact or billing table as a passenger table.
    name_cols=[i for i,v in enumerate(cells) if re.fullmatch(GUEST_LABEL,v,re.I)]
    if len(name_cols)!=1:continue
    keys=[next((k for k,pattern in labels.items() if pattern.fullmatch(v)),None) for v in cells]
    explicit=bool(re.search(r'hospede|passageiro|viajante|acompanhante|guest|passenger|traveller',crm_norm(cells[name_cols[0]])))
    if not (explicit or any(k in ('Nascimento','Idade','Tipo de passageiro') for k in keys)):continue
    columns=[(idx,'Nome' if idx==name_cols[0] else key) for idx,key in enumerate(keys) if key or idx==name_cols[0]]
    out.append('Passageiros')
    out.append(' | '.join(key for idx,key in columns))
    for values in table[header_index+1:header_index+51]:
     if not isinstance(values,list) or len(values)!=len(cells):continue
     if not str(values[name_cols[0]] or '').strip():continue
     out.append(' | '.join(' '.join(str(values[idx] or '').split()).replace('|',' ') for idx,key in columns))
    break
 return '\n'.join(out)[:20000]

def extract_passenger_records(text,previous):
 """Read explicitly linked passenger blocks and labelled table rows.
 A field without a clear owner is not assigned to any passenger."""
 import re
 text=unicodedata.normalize('NFKC',re.sub(r'[\ue000-\uf8ff]','',str(text or ''))).replace('\r','')
 people=[dict(p) for p in previous if isinstance(p,dict) and str(p.get('Nome') or '').strip()]
 for p in people:
  for key in PASSENGER_PROFILE_KEYS:
   if key in p and p[key] is not None:
    val=passenger_value(key,p[key])
    if val:p[key]=val
 labels=passenger_field_map()
 all_alias='|'.join('(?:'+a+')' for a in PASSENGER_ALIASES.values())
 field_re=re.compile(r'(?:^|\s*\|\s*|\s{2,}|;\s*|\s+)(?P<label>'+all_alias+r')\s*[:=]\s*',re.I)
 def add(person):
  name=passenger_value('Nome',person.get('Nome'))
  if not name:return
  person=dict(person,Nome=name)
  matches=[p for p in people if crm_norm(p.get('Nome'))==crm_norm(name) and not booking_person_conflict(p,person)]
  if len(matches)==1:
   p=matches[0]
   for key,val in person.items():
    if val and not p.get(key):p[key]=val
   return p
  if len(matches)>1:return None
  if any(crm_norm(p.get('Nome'))==crm_norm(name) for p in people):
   # Same name but conflicting identity: only accept explicitly distinct records.
   if not (person.get('Nascimento') or person.get('CPF') or person.get('Passaporte')):return None
  if len(people)>=50:return None
  people.append(person)
  return people[-1]
 def parse_fields(line):
  fields={};matches=list(field_re.finditer(line))
  for i,m in enumerate(matches):
   key=next((k for k,p in labels.items() if p.fullmatch(m['label'])),None)
   if not key:continue
   end=matches[i+1].start() if i+1<len(matches) else len(line)
   val=passenger_value(key,line[m.end():end].strip(' |;\t'))
   if val:fields[key]=val
  return fields
 # Cativa/other confirmations: one name, category, age and date on one row.
 row_re=re.compile(r'^(.+?)\s+(Adulto(?:s)?|Crian[cç]a(?:s)?|Infantil|Beb[êe]|Adult|Child|Infant)\s+(\d{1,3})\s+(\d{2}/\d{2}/\d{4}|\d{4}-\d{2}-\d{2})(?:\s*\|?\s*(.*))?$',re.I)
 named_re=re.compile(r'^\s*(?P<label>(?:Titular(?: da reserva)?|Respons[áa]vel pela reserva|Passageiro|Viajante|Acompanhante|Dependente)(?:\s*(?:n[º°.]\s*)?\d+)?|Nome(?: completo)?|Cliente)\s*[:|]\s*(?P<body>.+)$',re.I)
 section_re=re.compile(r'^\s*(?:Dados (?:dos? )?(?:passageiros|viajantes|acompanhantes)|Lista de passageiros|Passageiros|Viajantes|Acompanhantes)\s*:?\s*$',re.I)
 stop_re=re.compile(r'^\s*(?:Hospedagem|Hotel|A[ée]reo|Voos?|Servi[cç]os(?: contratados)?|Resumo(?: da viagem)?|Fornecedor|Operadora|Reserva|Confirma[cç][aã]o|Dados (?:da ag[êe]ncia|do hotel|da reserva)|Pagamento|Valor total|Pol[íi]tica(?: de cancelamento)?|Contato da ag[êe]ncia|Descrição|Seguro|Traslado|Transfer|Passeio|Total)(?:\s*(?:Localizador\s*:|:|$)|\s+[A-Z0-9])',re.I)
 active=None;in_people=False;empty=0;columns=None;pending_role=''
 def flush():
  nonlocal active
  if active:add(active);active=None
 lines=text.splitlines()
 for line_index,raw in enumerate(lines):
  line=raw.strip()
  if not line:
   empty+=1
   if empty>=2:flush();columns=None
   continue
  empty=0
  if section_re.fullmatch(line):flush();in_people=True;columns=None;continue
  heading=re.fullmatch(r'(Titular(?: da reserva)?|Passageiro|Viajante|Acompanhante|Dependente)(?:\s*(?:n[º°.]\s*)?\d+)?\s*:?\s*',line,re.I)
  if heading:
   flush();in_people=True;columns=None
   role_label=crm_norm(heading[1]);pending_role='Titular' if role_label.startswith('titular') else 'Acompanhante' if role_label in ('acompanhante','dependente') else ''
   continue
  if stop_re.match(line) and not (active and field_re.match(line)):flush();in_people=False;columns=None;pending_role='';continue
  # Explicit separated table columns (DOCX/XLSX, CSV, or PDF table extraction).
  parts=[x.strip() for x in re.split(r'\s*\|\s*|\t+|\s*;\s*',line)]
  if len(parts)>1:
   mapped=[]
   for v in parts:
    if re.fullmatch(r'(?:nome(?: completo)?|passageiro|viajante|acompanhante)',v,re.I):mapped.append('Nome')
    else:mapped.append(next((k for k,p in labels.items() if p.fullmatch(v)),None))
   if 'Nome' in mapped and any(k and k!='Nome' for k in mapped):
    flush();columns=mapped;in_people=True;continue
   if columns and len(parts)==len(columns):
    values={k:passenger_value(k,v) for k,v in zip(columns,parts) if k and v}
    if values.get('Nome'):flush();add(values);continue
  row=row_re.fullmatch(line)
  if row:
   vals={'Nome':row[1],'Tipo de passageiro':row[2],'Idade':row[3],'Nascimento':passenger_date(row[4])}
   if row[5]:vals.update(parse_fields(row[5]))
   flush();add(vals);in_people=True;continue
  m=named_re.fullmatch(line)
  if m:
   flush()
   lab=crm_norm(m['label']);body=m['body'];first=field_re.search(body)
   name=(body[:first.start()] if first else body).strip(' |;\t')
   known=any(crm_norm(p.get('Nome'))==crm_norm(name) for p in people)
   next_identity=any(any(k in parse_fields(line2.strip()) for k in ('Nascimento','CPF','Passaporte')) for line2 in lines[line_index+1:line_index+3] if line2.strip() and not named_re.match(line2))
   if lab=='cliente' and not known:continue
   if not name or (lab.startswith('nome') and not (in_people or known or next_identity or any(k in parse_fields(body) for k in ('Nascimento','CPF','Passaporte')))):
    active=None;continue
   vals={'Nome':name};vals.update(parse_fields(body))
   if lab.startswith('titular') or (lab=='responsavel pela reserva' and known):vals['_voucher_role']='Titular'
   elif lab.startswith(('acompanhante','dependente')):vals['_voucher_role']='Acompanhante'
   elif pending_role and lab.startswith('nome'):vals['_voucher_role']=pending_role
   pending_role=''
   if lab=='responsavel pela reserva' and not known:continue
   active=vals;in_people=True;columns=None;continue
  if active:
   values=parse_fields(line)
   if values:
    # Only use a line that actually starts with a passenger-specific field;
    # a global description containing "bagagem" does not identify a traveler.
    first_match=field_re.search(line)
    if first_match and not line[:first_match.start()].strip():
     for key,val in values.items():
      if not active.get(key):active[key]=val
      elif active[key]!=val and key in ('CPF','Nascimento','Passaporte'):
       active['Observações do passageiro']='Confira os dados: o PDF apresenta valores diferentes para '+key+' neste bloco.'
       active.pop(key,None)
     continue
   # Unknown content ends the explicit passenger block.
   flush()
   if columns:columns=None
 flush()
 titulars=[p for p in people if p.get('_voucher_role')=='Titular']
 if len(titulars)==1:people.insert(0,people.pop(people.index(titulars[0])))
 return people[:50]

def booking_passenger_form(form,previous):
 """Read each indexed card so fields can never slip to another row."""
 if form.get('passenger_cards')!='1':
  old=[dict(p) for p in previous]
  for i,person in enumerate(old):
   person['Nome']=form.get('nome'+str(i),'').strip()[:200]
   for key,label in [('birth','Nascimento'),('cpf','CPF'),('passaporte','Passaporte'),('validade','Validade do passaporte')]:
    person[label]=passenger_value(label,form.get(key+str(i),person.get(label,'')))
  selected=int(form.get('titular','-1'))
  if not 0<=selected<len(old) or not old[selected].get('Nome'):raise ValueError('Selecione o titular.')
  old.insert(0,old.pop(selected))
  return [p for p in old if p.get('Nome')]
 import re
 ids=form.getlist('passenger_id')
 if not 1<=len(ids)<=50 or len(set(ids))!=len(ids) or any(not re.fullmatch(r'[0-9]{1,3}',i) for i in ids):raise ValueError('Lista de passageiros inválida.')
 selected=form.get('titular','')
 if selected not in ids:raise ValueError('Selecione o titular.')
 byid={}
 for idx in ids:
  p=dict(previous[int(idx)]) if int(idx)<len(previous) and isinstance(previous[int(idx)],dict) else {}
  p.pop('_voucher_role',None)
  for field_index,(key,_,_) in enumerate(PASSENGER_FIELDS):
   raw=form.get('p_'+idx+'_'+str(field_index),'').strip()
   val=passenger_value(key,raw)
   if raw and not val:raise ValueError('Confira o campo '+key+' de cada passageiro.')
   if key in p or val:p[key]=val
  if not p.get('Nome'):
   if any(p.get(k) for k in PASSENGER_VISIBLE_FIELDS):raise ValueError('Informe o nome do passageiro que possui dados preenchidos.')
   continue
  byid[idx]=p
 if selected not in byid:raise ValueError('Informe o nome do titular.')
 return [byid[selected]]+[byid[i] for i in ids if i!=selected and i in byid]

# Travel dates take priority over accommodation dates. Only labelled dates
# are trusted; an isolated arrival is not mistaken for the return trip.
def voucher_date(value):
 import re
 v=crm_norm(value)
 m=re.fullmatch(r'(\d{1,2})\s*(?:de\s+)?([a-z]+)\s*(?:de\s+)?(20\d{2})',v)
 if m:
  months={'jan':1,'fev':2,'feb':2,'mar':3,'abr':4,'apr':4,'mai':5,'may':5,'jun':6,'jul':7,'ago':8,'aug':8,'set':9,'sep':9,'out':10,'oct':10,'nov':11,'dez':12,'dec':12}
  try:return date(int(m[3]),months[m[2][:3]],int(m[1])).isoformat()
  except (ValueError,KeyError):return ''
 return passenger_date(v)

def prioritize_voucher_dates(d,text):
 import re
 norm=crm_norm(text)
 pattern=r'(?:20\d{2}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]20\d{2}|\d{1,2}\s+(?:de\s+)?[a-z]{3,10}\s+(?:de\s+)?20\d{2})'
 def values(labels):
  # A label may be followed by a colon, a table separator, or the next line.
  p=r'(?:^|[|;]|\s+)\s*(?:'+labels+r')\s*(?:[:|=\-]\s*|\s+)('+pattern+r')\b'
  out=[]
  for m in re.finditer(p,norm,re.M):
   raw=m[1]
   if re.fullmatch(r'\d{1,2}[/.-]\d{1,2}[/.-]20\d{2}',raw):
    a,b,y=re.split('[./-]',raw);raw=f'{int(a):02d}/{int(b):02d}/{y}'
   if re.fullmatch(r'20\d{2}[-/]\d{1,2}[-/]\d{1,2}',raw):
    y,a,b=re.split('[-/]',raw);raw=f'{y}-{int(a):02d}-{int(b):02d}'
   dt=voucher_date(raw)
   if dt and dt not in out:out.append(dt)
  return out
 start=values(r'(?:data\s+(?:de\s+|do\s+)?)?embarque(?:\s+(?:de\s+)?ida)?')
 if not start:start=values(r'(?:data\s+(?:de\s+|do\s+)?)?(?:ida|partida(?:\s+de\s+ida)?|saida(?:\s+de\s+ida)?|departure(?:\s+date)?)')
 end=values(r'(?:data\s+(?:de\s+|do\s+)?)?(?:desembarque|chegada)\s+(?:final|de\s+retorno|de\s+volta)')
 if not end:
  returns=values(r'(?:data\s+(?:de\s+|do\s+)?)?(?:retorno|volta|return(?:\s+date)?)')
  arrivals=values(r'(?:data\s+(?:de\s+|do\s+)?)?desembarque')
  # Do not confuse the outbound arrival with the final return. A single
  # explicitly labelled arrival on/after the return is the final landing.
  if len(returns)==1 and arrivals:
   final_arrivals=[dt for dt in arrivals if dt>=returns[0]]
   end=final_arrivals or returns
  else:end=returns or arrivals
 checkin=values(r'(?:data\s+(?:de\s+)?)?check[ -]?in')
 checkout=values(r'(?:data\s+(?:de\s+)?)?check[ -]?out')
 # Keep a hotel-only confirmation usable, but explicitly label its dates.
 if not d.get('ida') and len(checkin)==1:d['ida']=checkin[0]
 if not d.get('volta') and len(checkout)==1:d['volta']=checkout[0]
 if len(checkin)==1 and not d.get('checkin'):d['checkin']=checkin[0]
 if len(checkout)==1 and not d.get('checkout'):d['checkout']=checkout[0]
 warnings=[]
 if 'aereo localizador:' in norm and 'voo operado por' in norm:
  blocks=re.findall(r'^\s*(ida|volta)\s+[^\n]*\n(.*?)(?=^\s*(?:ida|volta)\s+[^\n]*\n|\Z)',norm,re.M|re.S)
  inferred={}
  for direction,block in blocks:
   # Stop at the end of the actual itinerary, not later policy text.
   section=block.split('voo operado por',1)[0]
   if 'duracao' not in section:continue
   short=re.findall(r'\([a-z]{2}\)\s*-\s*(\d{1,2})\s+([a-z]{3})(?:\s+(20\d{2}))?',section)
   if len(short)<2:continue
   day,month,year=short[0 if direction=='ida' else -1]
   anchor=passenger_date(d.get('ida' if direction=='ida' else 'volta'))
   if year:chosen=voucher_date(f'{day} {month} {year}')
   elif anchor:
    base=date.fromisoformat(anchor)
    candidates=[voucher_date(f'{day} {month} {y}') for y in (base.year-1,base.year,base.year+1)]
    near=[v for v in candidates if v and abs((date.fromisoformat(v)-base).days)<=14]
    chosen=near[0] if len(near)==1 else ''
   else:chosen=''
   if chosen:inferred.setdefault(direction,[]).append(chosen)
  if not start and len(inferred.get('ida',[]))==1:
   start=inferred['ida'];warnings.append('Embarque identificado no trecho aéreo; confira o ano com o voucher.')
  if not end and len(inferred.get('volta',[]))==1:
   end=inferred['volta'];warnings.append('Desembarque identificado no trecho aéreo; confira o ano com o voucher.')
 if len(start)==1:d['ida']=start[0]
 elif len(start)>1:d['ida']='';warnings.append('Mais de uma data de embarque foi identificada. Selecione a correta.')
 if len(end)==1:d['volta']=end[0]
 elif len(end)>1:d['volta']='';warnings.append('Mais de uma data de desembarque/retorno foi identificada. Selecione a correta.')
 if d.get('ida') and d.get('volta') and d['ida']>d['volta']:
  d['volta']='';warnings.append('As datas encontradas não estão em ordem cronológica. Confira o desembarque.')
 if not start or not end:warnings.append('Datas sem identificação explícita de embarque/desembarque podem ser de hospedagem. Confira com o voucher.')
 d['voucher_date_warning']=' '.join(warnings)
 return d

# Additional voucher formats: guest lists, hotel blocks and itineraries.
# Only documented data is populated. Unknown or ambiguous values remain blank.
VOUCHER_DATE_RE=r'(?:20\d{2}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]20\d{2}|\d{1,2}\s+(?:de\s+)?[A-Za-zÀ-ÿ]{3,10}\s+(?:de\s+)?20\d{2})'
VOUCHER_TIME_RE=r'(?<!\d)(?:[0-2]?\d\s*:\s*[0-5]\d(?:[ \t]*[AaPp][Mm])?|[0-2]?\d[ \t]*[hH][0-5]\d|[0-2]?\d[ \t]*[hH](?!\w)|meio[- ]dia|midnight|noon)(?!\d)'
GUEST_LABEL=r'(?:nome(?:\s+(?:completo|do\s+h[oó]spede|dos\s+h[oó]spedes|do\s+passageiro|dos\s+passageiros|do\s+viajante))?|h[oó]spedes?(?:\s+principal)?|passageir[oa]s?|viajantes?|acompanhantes?|dependentes?|guest(?:\s+name)?s?|travell?ers?|passengers?|titular(?:\s+da\s+reserva)?)'

def voucher_date_parts(text):
 import re
 out=[]
 for m in re.finditer(VOUCHER_DATE_RE,str(text or ''),re.I):
  raw=m.group()
  if re.fullmatch(r'\d{1,2}[/.-]\d{1,2}[/.-]20\d{2}',raw):
   a,b,y=re.split('[./-]',raw);raw=f'{int(a):02d}/{int(b):02d}/{y}'
  elif re.fullmatch(r'20\d{2}[-/]\d{1,2}[-/]\d{1,2}',raw):
   y,a,b=re.split('[-/]',raw);raw=f'{y}-{int(a):02d}-{int(b):02d}'
  dt=voucher_date(raw)
  if dt:out.append(dt)
 return out

def voucher_time_parts(text):
 import re
 out=[]
 for m in re.finditer(VOUCHER_TIME_RE,str(text or ''),re.I):
  raw=crm_norm(m.group()).replace(' ','')
  if raw in ('meio-dia','meiodia','noon'):hour,minute=12,0
  elif raw=='midnight':hour,minute=0,0
  else:
   match=re.fullmatch(r'(\d{1,2})[:h](\d{2})?(am|pm)?',raw)
   if not match:continue
   hour=int(match[1]);minute=int(match[2] or 0)
   if match[3]:
    if not 1<=hour<=12:continue
    hour=hour%12+(12 if match[3]=='pm' else 0)
  if 0<=hour<24 and 0<=minute<60:out.append(f'{hour:02d}:{minute:02d}')
 return out

def voucher_unique(items):
 values=list(dict.fromkeys(v for v in items if v))
 return values[0] if len(values)==1 else ''

def voucher_label_values(text,aliases):
 """Read label/value pairs, including a value on the next physical line."""
 import re
 lines=str(text or '').splitlines();out=[]
 for i,raw in enumerate(lines):
  raw=re.sub(r'[\ue000-\uf8ff]','',raw).strip()
  m=re.match(r'^(?:'+aliases+r')(?=\s|:|\||$)[ \t]*[:|=–-]?[ \t]*(.*)$',raw,re.I)
  if not m:continue
  value=m[1].strip(' |:–-')
  if not value:
   if i+1<len(lines):value=lines[i+1].strip(' |:–-')
  if value:out.append(value[:500])
 return out

def voucher_candidate_hotel(value):
 import re
 v=' '.join(str(value or '').split()).strip(' -:|')
 # Separate a printed hotel's name from adjacent labelled fields.
 v=re.split(r'\s+(?=(?:Endere[cç]o|Telefone|WhatsApp|Check[ -]?in|Check[ -]?out|Localizador|Reserva|Categoria|Regime)\s*[:|])',v,1,flags=re.I)[0].strip()
 n=crm_norm(v)
 if not v or len(v)>180 or not re.search(r'[A-Za-zÀ-ÿ]',v) or re.search(r'\d{2}/\d{2}/|@|https?://',v,re.I):return ''
 if re.match(r'^(?:hotel|hospedagem|acomodacao|propriedade|estabelecimento|localizador|reserva|check[ -]?(?:in|out)|entrada|saida|data|horario|telefone|whatsapp|endereco|contato|passageiros?|hospedes?|quarto|apartamento|regime|alimentacao|observacoes|politica|informacoes|servicos|voucher|fornecedor|operadora|nome do hotel)(?:\s*[:|]|$)',n):return ''
 if re.match(r'^(?:localizador|codigo|numero|reserva|confirmacao|politica|instrucoes|informacoes|contato|documento|servico|taxa|pagamento|periodo|noites|adultos|criancas)\b',n):return ''
 return v

def voucher_hotel_details(d,text):
 import re
 d=dict(d);lines=str(text or '').splitlines()
 choices=[]
 for v in voucher_label_values(text,r'nome\s+(?:do\s+hotel|da\s+hospedagem|da\s+propriedade|do\s+estabelecimento)|hotel(?:\s+(?:contratado|reservado))?|hospedagem|acomoda[cç][aã]o|estabelecimento|propriedade|accommodation|hotel\s+name|property\s+name'):
  item=voucher_candidate_hotel(v)
  if item:choices.append(item)
 # Several supplier vouchers use a heading followed by a locator and hotel name.
 for i,line in enumerate(lines):
  if re.match(r'^\s*(?:hospedagem|hotel|acomoda[cç][aã]o)\s+(?:localizador|reserva|c[oó]digo)\s*:',line,re.I):
   for next_line in lines[i+1:i+3]:
    item=voucher_candidate_hotel(next_line)
    if item:choices.append(item);break
 if not choices and not d.get('hotel'):
  for i,line in enumerate(lines):
   if not re.search(r'\b(?:check[ -]?in|check[ -]?out)\b',line,re.I):continue
   for nearby in lines[max(0,i-5):i]:
    if re.search(r'\b(?:hotel|resort|pousada|hostel|apart hotel|inn|suites|palace|flat)\b',nearby,re.I):
     item=voucher_candidate_hotel(nearby)
     if item and not re.search(r'[.!?]$|\b(?:do hotel|da hospedagem|no hotel|ao hotel|pelo hotel)\b',item,re.I):choices.append(item)
 # Prefer structured parser result; never guess if several accommodations differ.
 if not voucher_candidate_hotel(d.get('hotel')):d['hotel']=voucher_unique(choices)
 # Split check-in/out from one-line blocks and two-column headers.
 date_values={'checkin':[],'checkout':[]};time_values={'checkin':[],'checkout':[]}
 label=re.compile(r'(?<!\w)(?P<kind>check\s*[-–]?\s*in|check\s*[-–]?\s*out|data\s+de\s+entrada|data\s+de\s+sa[ií]da|arrival\s+date|departure\s+date)(?!\w)',re.I)
 for i,line in enumerate(lines):
  matches=list(label.finditer(line))
  if not matches:continue
  # Hotel arrival/departure aliases are only valid near accommodation headings.
  if not re.search(r'check\s*[-–]?\s*(?:in|out)',line,re.I):
   vicinity=' '.join(lines[max(0,i-8):i+1])
   if not re.search(r'\b(?:hotel|hospedagem|acomoda[cç][aã]o|accommodation)\b',vicinity,re.I):continue
  # Headers with both dates underneath (often PDF columns).
  if len(matches)==2 and not voucher_date_parts(line) and not voucher_time_parts(line) and i+1<len(lines):
   following=lines[i+1];ds=voucher_date_parts(following);ts=voucher_time_parts(following)
   if len(ds)==2:
    for idx,m in enumerate(matches):
     key='checkin' if 'in' in crm_norm(m['kind']).replace(' ','') or 'entrada' in crm_norm(m['kind']) or 'arrival' in crm_norm(m['kind']) else 'checkout'
     date_values[key].append(ds[idx])
     if len(ts)==2:time_values[key].append(ts[idx])
    continue
  for idx,m in enumerate(matches):
   kind=crm_norm(m['kind']).replace(' ','');key='checkin' if 'checkin' in kind.replace('-','').replace('–','') or 'entrada' in kind or 'arrival' in kind else 'checkout'
   value=line[m.end():matches[idx+1].start() if idx+1<len(matches) else len(line)]
   # Do not parse age, late check-in, terms, or end of check-in as arrival time.
   prefix=crm_norm(line[:m.start()])
   if re.search(r'idade|fim do|fim de|antecipad|tardi|late|early|taxa|politica',prefix):continue
   if not value.strip(' :|–-') and len(matches)==1 and i+1<len(lines):
    if not label.search(lines[i+1]):value=lines[i+1].strip()
   dates=voucher_date_parts(value);times=voucher_time_parts(value)
   if dates:date_values[key].extend(dates[:1])
   if times:time_values[key].extend(times[:1])
 for key in ('checkin','checkout'):
  old=str(d.get(key) or '')
  existing_date=voucher_unique(voucher_date_parts(old));existing_time=voucher_unique(voucher_time_parts(old))
  dt=d.get(key+'_date') or voucher_unique(date_values[key]) or existing_date
  tm=d.get(key+'_time') or voucher_unique(time_values[key]) or existing_time
  d[key+'_date']=dt or '';d[key+'_time']=tm or ''
  # Preserve human-readable combined fields used by older screens.
  d[key]=' '.join(x for x in (dt,tm) if x) or old
 if d['checkin_date'] and d['checkout_date'] and d['checkin_date']>d['checkout_date']:
  d['checkout_date']='';d['checkout']=d.get('checkout_time','')
  d['voucher_hotel_warning']='As datas da hospedagem estão inconsistentes. Confira o check-out.'
 elif len(set(date_values['checkin']))>1 or len(set(date_values['checkout']))>1 or len(set(time_values['checkin']))>1 or len(set(time_values['checkout']))>1:
  d['voucher_hotel_warning']='Há mais de um horário ou data de hospedagem no documento. Confira os campos antes de integrar.'
 # Fallback hotel-only stays: never override explicitly extracted flight dates.
 if not d.get('ida') and d.get('checkin_date'):d['ida']=d['checkin_date']
 if not d.get('volta') and d.get('checkout_date'):d['volta']=d['checkout_date']
 return d

def voucher_guest_name(value):
 import re
 v=' '.join(str(value or '').split()).strip(' |:;–-')
 v=re.sub(r'^(?:\d{1,2}[.)-]\s*|[-•]\s*)','',v)
 v=re.sub(r'^(?:Sr\.?|Sra\.?|Mr\.?|Mrs\.?|Ms\.?|Miss)\s+','',v,flags=re.I)
 v=re.sub(r'\s+(?:\(?\s*(?:Adult[oa]|Crian[cç]a|Infantil|Beb[êe]|ADT|CHD|INF|Adult|Child|Infant)\s*\)?)(?:\s+\d{1,3}(?:\s+anos?)?)?$','',v,flags=re.I).strip()
 if re.fullmatch(r"[A-Za-zÀ-ÿ'’-]+/[A-Za-zÀ-ÿ'’ -]+",v):v=' '.join(reversed(v.split('/',1)))
 if not 2<=len(v.split())<=10 or len(v)>160 or not re.fullmatch(r"[A-Za-zÀ-ÿ'’-]+(?:\s+[A-Za-zÀ-ÿ'’-]+)+",v):return ''
 n=crm_norm(v)
 if re.search(r'\b(?:hotel|hospedagem|reserva|voucher|aereo|voo|checkin|checkout|check|localizador|documento|nascimento|passaporte|cpf|quarto|categoria|alimentacao|regime|endereco|telefone|whatsapp|operadora|agencia|contato|pagamento|politica|cancelamento|servicos|traslado|transfer|passeio|seguro|valor|total|adultos|criancas|passageiros|hospedes|viajantes|acompanhantes|titular|nome|cliente|guest|passenger|room|breakfast|observacoes|informacoes|termos|condicoes|noites|cafe|manha|meia|pensao|inclusive|destino|embarque|desembarque|horario|bagagem|assento|dados|obrigatorio|identificacao|atendimento)\b',n):return ''
 return v

def voucher_guest_list(text,prior):
 """Read names-only guest lists and tables in an explicitly identified passenger section."""
 import re
 people=[dict(x) for x in prior if isinstance(x,dict) and x.get('Nome')]
 lines=str(text or '').splitlines()
 inside=False;header=None;count=0;pending=''
 def append(name,extra=None,role=''):
  name=voucher_guest_name(name)
  if not name:return False
  entry={'Nome':name,**(extra or {})}
  if role:entry['_voucher_role']=role
  match=next((p for p in people if crm_norm(p.get('Nome'))==crm_norm(name)),None)
  if match:
   for k,v in entry.items():
    if v and not match.get(k):match[k]=v
  elif len(people)<50:people.append(entry)
  return True
 aliases=passenger_field_map()
 for i,raw in enumerate(lines):
  raw=re.sub(r'[\ue000-\uf8ff]','',raw).strip()
  raw=re.sub(r'(?<=[A-Za-zÀ-ÿ])\(s\)', 's', raw,flags=re.I)
  raw=re.sub(r'(?<=[A-Za-zÀ-ÿ])\(as\)', 'as', raw,flags=re.I)
  if not raw:
   count+=1
   if count>=2:inside=False;header=None;pending=''
   continue
  count=0
  explicit=re.match(r'^(?:dados\s+(?:d[oa]s?\s+)?|lista\s+(?:d[oa]s?\s+)?|rela[cç][aã]o\s+(?:d[oa]s?\s+)?|nomes?\s+(?:d[oa]s?\s+)?)?(?:h[oó]spedes?|passageir[oa]s?|viajantes?|acompanhantes?|dependentes?|guests?|passengers?|rooming\s+list|guest\s+(?:list|names?)|passenger\s+(?:list|names?))(?:\s+(?:da reserva|do quarto|inclu[ií]dos))?(?:\s*\(\d+\)|\s+\d+)?\s*[:|–-]?\s*$',raw,re.I)
  if explicit:inside=True;header=None;pending='';continue
  labeled=re.match(r'^(?P<lab>'+GUEST_LABEL+r')(?:\s*(?:n[º°.]\s*)?\d+)?\s*[:|–-]\s*(?P<val>.+)$',raw,re.I)
  if labeled and (inside or not crm_norm(labeled['lab']).startswith('nome') or crm_norm(labeled['lab']) not in ('nome','nome completo')):
   lab=crm_norm(labeled['lab']);val=labeled['val']
   # Keep labeled dates/documents bound to the same physical line.
   tail=re.split(r'\s+(?=(?:CPF|RG|Nascimento|Data de nascimento|Passaporte|Idade|Tipo)\s*[:=])',val,1)
   role='Titular' if lab.startswith('titular') or lab=='hospede principal' else 'Acompanhante' if lab.startswith(('acompanhante','dependente')) else ''
   extra={}
   if len(tail)>1:
    for k,rx in [('Nascimento',r'(?:nascimento|data de nascimento)\s*:\s*('+VOUCHER_DATE_RE+r')'),('CPF',r'CPF\s*:\s*([\d.\-]{11,14})'),('Idade',r'Idade\s*:\s*(\d{1,3})')]:
     m=re.search(rx,tail[1],re.I)
     if m:
      val=passenger_value(k,m[1])
      if val:extra[k]=val
   vals=re.split(r'\s*[;|]\s*|\s+/\s+|\s*,\s*(?=[A-Za-zÀ-ÿ]+\s+[A-Za-zÀ-ÿ]+)',tail[0])
   for idx,val in enumerate(vals):append(val,extra if len(vals)==1 else {},role if idx==0 else '')
   inside=True;header=None;continue
  if re.match(r'^(?:hotel|hospedagem|acomoda[cç][aã]o|voos?|a[ée]reo|servi[cç]os|seguro|transfer|traslado|reserva|localizador|pagamento|valor|total|pol[ií]tica|observa[cç][õo]es|informa[cç][õo]es|documentos?|dados da (?:ag[eê]ncia|reserva)|check[ -]?(?:in|out)|endereço|telefone|whatsapp|operadora|fornecedor|contato|categoria|quarto|apartamento)\b',raw,re.I):
   inside=False;header=None;pending='';continue
  parts=[p.strip() for p in re.split(r'\s*\|\s*|\s*;\s*|\t+|\s{2,}',raw)]
  mapped=['Nome' if re.fullmatch(GUEST_LABEL,v,re.I) else next((k for k,rx in aliases.items() if rx.fullmatch(v)),None) for v in parts]
  if 'Nome' in mapped and (inside or any(k in ('Nascimento','Idade','CPF','Passaporte','Tipo de passageiro') for k in mapped)):
   inside=True;header=mapped;continue
  if not inside:continue
  if header and len(parts)==len(header):
   obj={k:passenger_value(k,v) for k,v in zip(header,parts) if k};nm=obj.pop('Nome','')
   if append(nm,obj):continue
  # Many unruled supplier guest lists put a name plus ADT/age/DOB on one row.
  m=re.fullmatch(r'(.+?)\s+(Adult[oa]|Crian[cç]a|Infantil|Beb[êe]|ADT|CHD|INF|Adult|Child|Infant)(?:\s+(\d{1,3})(?:\s+anos?)?)?(?:\s+('+VOUCHER_DATE_RE+r'))?',raw,re.I)
  if m:
   extra={'Tipo de passageiro':m[2]}
   if m[3]:extra['Idade']=passenger_value('Idade',m[3])
   if m[4]:extra['Nascimento']=voucher_unique(voucher_date_parts(m[4]))
   if append(m[1],extra):continue
  # Name-only rows are accepted exclusively in a guest heading.
  if append(raw):continue
  if len(parts)>1 and all(voucher_guest_name(p) for p in parts):
   for part in parts:append(part)
   continue
  # An unidentified row closes the list; never read names from policy paragraphs.
  if not re.fullmatch(r'(?:nome(?: completo)?|h[oó]spede|passageiro|idade|tipo|adultos?\s*[:=]?\s*\d+|[-–]+)',raw,re.I):inside=False;header=None
 titles=[p for p in people if p.get('_voucher_role')=='Titular']
 if len(titles)==1:people.insert(0,people.pop(people.index(titles[0])))
 return people[:50]

AIRLINE_NAMES=r'(?:LATAM(?: Airlines(?: Brasil)?)?|GOL(?: Linhas A[eé]reas)?|Azul(?: Linhas A[eé]reas)?|TAP(?: Air Portugal)?|Air Europa|Air France|KLM|Iberia|British Airways|Lufthansa|Copa Airlines|Aerol[ií]neas Argentinas|American Airlines|Delta(?: Air Lines)?|United(?: Airlines)?|Emirates|Qatar Airways|Turkish Airlines|Ethiopian Airlines|Avianca|JetSMART|Sky Airline|Air Canada|Aeromexico|Swiss(?: International Air Lines)?|ITA Airways|South African Airways|Etihad(?: Airways)?|Air China|Singapore Airlines|Japan Airlines|ANA|Royal Air Maroc|Porter Airlines|Southwest(?: Airlines)?)'
def voucher_flight_details(text,previous,d):
 """Per-flight strings retain airline, number, departure/arrival dates, times, airports."""
 import re
 lines=[re.sub(r'[\ue000-\uf8ff]','',x).strip() for x in str(text or '').splitlines()]
 outputs=[]
 def short_date(value,anchor):
  if not anchor:return ''
  base=passenger_date(anchor)
  if not base:return ''
  base=date.fromisoformat(base)
  candidates=[voucher_date(f'{value} {y}') for y in (base.year-1,base.year,base.year+1)]
  near=[v for v in candidates if v and abs((date.fromisoformat(v)-base).days)<=7]
  return near[0] if len(near)==1 else ''
 def put(value):
  v=' '.join(str(value).split()).strip(' |')
  if v and v not in outputs and len(outputs)<100:outputs.append(v[:500])
 def company(line):
  m=re.search(r'\b'+AIRLINE_NAMES+r'\b',line,re.I)
  return m[0] if m else ''
 def flight_number(line):
  m=re.search(r'\b(?:voo|flight|n[úu]mero do voo)\s*(?:n[º°.]\s*)?[:#-]?\s*((?:[A-Z0-9]{2}\s*)?\d{2,5}[A-Z]?)\b',line,re.I)
  return m[1].upper().strip() if m else ''
 direction=''
 # Supplier itinerary with departure and arrival clocks on a single line.
 pair=re.compile(r'(\d{1,2}:\d{2})\s+([A-Z]{3})\s+(?:Dura[cç][aã]o\s+|[→➜]\s*|[-–]\s*)?(\d{1,2}:\d{2})\s+([A-Z]{3})',re.I)
 for i,line in enumerate(lines):
  if re.match(r'^(?:trecho\s+)?(?:ida|embarque|outbound)\b',line,re.I):direction='ida'
  elif re.match(r'^(?:trecho\s+)?(?:volta|retorno|return|inbound)\b',line,re.I):direction='volta'
  m=pair.search(line)
  if not m:continue
  # Stop at the next flight or service; do not steal its company or date.
  block=[line]
  for following in lines[i+1:i+8]:
   if pair.search(following) or re.match(r'^(?:ida|volta|retorno|hotel|hospedagem|servi[cç]os|bagagens|passageiros)\b',following,re.I):break
   block.append(following)
  joined=' '.join(block)
  a=company(joined);number=flight_number(joined)
  if not a:
   for idx,x in enumerate(block):
    if re.search(r'voo operado por|companhia a[eé]rea|operated by',x,re.I):
     rest=re.split(r'voo operado por|companhia a[eé]rea|operated by',x,flags=re.I,maxsplit=1)[1].strip(' :|')
     a=(rest or (block[idx+1] if idx+1<len(block) else '')).split(' Classe:')[0].split(' Voo:')[0].strip()[:80]
     if re.search(r'\d|@|telefone|whatsapp',a,re.I):a=''
     break
  dates=voucher_date_parts(joined)
  dep=dates[0] if dates else '';arr=dates[-1] if len(dates)>1 else ''
  if not dates:
   # Keep physical airport-date positions even when one month is unreadable.
   short=re.findall(r'\([A-Z]{2}\)\s*[-–]\s*(\d{1,2})\s*([A-Za-zÀ-ÿ]{3,12})',joined,re.I)
   anchor=d.get('ida' if direction=='ida' else 'volta' if direction=='volta' else '')
   if len(short)>=2:
    dep=short_date(' '.join(short[0]),anchor);arr=short_date(' '.join(short[-1]),anchor)
   elif len(short)==1:dep=short_date(' '.join(short[0]),anchor)
  put(('Ida | ' if direction=='ida' else 'Volta | ' if direction=='volta' else '')+'Saída: '+(' '.join(x for x in (dep,m[1],m[2].upper()) if x))+' | Chegada: '+(' '.join(x for x in (arr,m[3],m[4].upper()) if x))+(' | Companhia: '+a if a else '')+(' | Voo: '+number if number else ''))
 # Label-based itineraries and tables: each row/block retains the data as printed.
 # A company on its own is not sufficient to invent any flight.
 current=[];active=False
 def finish():
  if not current:return
  joined=' | '.join(current)
  dates=voucher_date_parts(joined);times=voucher_time_parts(joined)
  if (dates or times) and (flight_number(joined) or company(joined) or re.search(r'companhia\s+a[eé]rea|operado por|operated by',joined,re.I)) and re.search(r'voo|flight|a[eé]reo|companhia',joined,re.I):
   put(joined)
 for i,line in enumerate(lines):
  if not line:continue
  if pair.search(line):
   finish();current=[];active=False;continue
  # self-contained flight lines, such as 05/02/2027 LATAM LA1234 GRU 23:20 FOR 02:45
  if (company(line) or flight_number(line)) and voucher_time_parts(line) and (voucher_date_parts(line) or len(re.findall(r'\b[A-Z]{3}\b',line))>=2):
   finish();current=[];put(line);active=False;continue
  if re.match(r'^(?:hotel|hospedagem|acomoda[cç][aã]o|check[ -]?(?:in|out)|servi[cç]os|passeios|seguro|transfer|traslado|passageiros|h[oó]spedes|carro|pagamento|pol[ií]tica|bagagem)\b',line,re.I):
   finish();current=[];active=False;continue
  # Recognize explicit table columns, then pair the following row in printed order.
  parts=[x.strip() for x in re.split(r'\s*\|\s*|\t+|\s{2,}',line)]
  header_norm=[crm_norm(x) for x in parts]
  if len(parts)>=3 and any(re.search(r'companhia|airline',x) for x in header_norm) and any(re.search(r'voo|flight',x) for x in header_norm) and any(re.search(r'data|horario|saida|partida|chegada|departure|arrival',x) for x in header_norm):
   for nextrow in lines[i+1:i+15]:
    row=[x.strip() for x in re.split(r'\s*\|\s*|\t+|\s{2,}',nextrow)]
    if len(row)!=len(parts) or not (voucher_time_parts(nextrow) or voucher_date_parts(nextrow)):break
    put(' | '.join(k+': '+v for k,v in zip(parts,row) if v))
   continue
  begins=re.match(r'^(?:a[eé]reo|voos?\s+(?:de\s+ida|de\s+volta|de\s+retorno)|trecho(?:\s+\d+|\s+de\s+ida|\s+de\s+volta)?|flight\s+(?:details|\d+)|companhia\s+a[eé]rea|voo\s*(?:n[º°.]\s*)?[:#])(?:\s*[:|]|\s|$)',line,re.I)
  if begins:
   if current and (flight_number(line) or company(line)) and (flight_number(' '.join(current)) and voucher_time_parts(' '.join(current))):finish();current=[]
   active=True;current.append(line);continue
  if active and re.match(r'^(?:companhia|operado por|operated by|airline|voo|flight|data|hor[aá]rio|sa[ií]da|partida|chegada|origem|destino|aeroporto|embarque|desembarque|dia|departure|arrival|from|to|localizador|classe)\b',line,re.I):
   current.append(line)
   if len(current)>=20:finish();current=[];active=False
  elif active and (voucher_date_parts(line) or voucher_time_parts(line) or company(line)):
   current.append(line)
  elif active:
   finish();current=[];active=False
 finish()
 # Replace the shorter legacy Cativa row only when both clock/airport pairs
 # match the richer row, keeping manually entered or distinct flights.
 result=[]
 for old in previous or []:
  old=str(old)
  leg=re.search(r'(\d{1,2}:\d{2})\s+([A-Z]{3}).*?(\d{1,2}:\d{2})\s+([A-Z]{3})',old,re.I)
  if leg and any((leg[1]+' '+leg[2]) in row and (leg[3]+' '+leg[4]) in row for row in outputs):continue
  if re.fullmatch(r'(?:[A-Z0-9]{2}\s*)?\d{2,5}[A-Z]?',old.strip(),re.I) and any(re.search(r'\b'+re.escape(old.strip())+r'\b',row,re.I) for row in outputs):continue
  if old not in result:result.append(old)
 for row in outputs:
  if row not in result:result.append(row)
 return result[:100]


def voucher_pdf_layout(raw,d,allow_ocr=True):
 """Second PDF pass preserves the page's columns, and OCRs only a small
 number of image-heavy pages when core fields remain unavailable."""
 import pdfplumber
 def incomplete():
  return not (d.get('hotel') and any(p.get('Nome') for p in d.get('people',[])) and d.get('checkin_time') and d.get('checkout_time'))
 def add_text(text):
  nonlocal d
  if not text.strip():return
  prior=[p for p in d.get('people',[]) if p.get('Nome')]
  found=voucher_guest_list(text,extract_passenger_records(text,prior))
  if found:d['people']=found
  d=voucher_hotel_details(d,text)
  d['services']=merge_services(d.get('services',[]),extract_service_sections(text,d.get('ida',''),d.get('volta','')))
  d['flights']=voucher_flight_details(text,d.get('flights',[]),d)
 try:
  with pdfplumber.open(io.BytesIO(raw)) as pdf:
   if len(pdf.pages)>30:return d
   layout='\n'.join((pg.extract_text(layout=True) or '') for pg in pdf.pages)
   # Read a secondary physical layout only when it can add missing details.
   if incomplete() or not d.get('flights'):add_text(layout[:90000])
   else:d['services']=merge_services(d.get('services',[]),extract_service_sections(layout[:90000],d.get('ida',''),d.get('volta','')))
   if allow_ocr and incomplete():
    try:
     import pytesseract
     langs=pytesseract.get_languages(config='')
     lang='por+eng' if 'por' in langs and 'eng' in langs else 'por' if 'por' in langs else 'eng'
     pages=[]
     for pg in pdf.pages[:10]:
      area=max(float(pg.width)*float(pg.height),1)
      large_image=any(float(img.get('width',0))*float(img.get('height',0))/area>.2 for img in pg.images)
      if large_image or len((pg.extract_text() or '').strip())<100:pages.append(pg)
     for pg in pages[:2]:
      try:add_text(pytesseract.image_to_string(pg.to_image(resolution=150).original,lang=lang,timeout=6))
      except Exception:continue
      if not incomplete():break
    except Exception:pass
 except Exception:
  # The primary text/known-format parser remains usable even if the optional
  # layout or OCR engine isn't available on the hosting plan.
  pass
 if not d.get('people'):d['people']=[{'Nome':'','Nascimento':''}]
 return d

def enrich_booking(d,text):
 import re
 d=dict(d);text=str(text or '')
 d['source_text']=text[:60000]
 d=prioritize_voucher_dates(d,text)
 d=voucher_hotel_details(d,text)
 d['services']=merge_services(d.get('services',[]),extract_service_sections(text,d.get('ida',''),d.get('volta','')))
 def value(*labels):
  for label in labels:
   m=re.search(r'^[ \t]*(?:'+label+r')[ \t]*[:|][ \t]*([^\n|]+)',text,re.I|re.M)
   if m and not re.match(r'^(?:WhatsApp|Telefone|E-mail|Contato|Check[ -]?(?:in|out)|Localizador|Endere[cç]o|Data)\s*:',m[1].strip(),re.I):return m[1].strip()[:500]
  return ''
 for key,labels in {'hotel_address':('Endereço do hotel','Endereço'), 'regime':('Regime','Alimentação','Regime de alimentação'), 'quarto':('Quarto','Categoria do quarto','Tipo de quarto'), 'operadora':('Operadora','Fornecedor'), 'hloc':('Localizador do hotel','Hospedagem Localizador'), 'aloc':('Localizador aéreo','Aéreo Localizador'), 'protection':('Proteção de cancelamento','Cobertura','Seguro viagem'), 'cancelamento':('Política de cancelamento',)}.items():
  if not d.get(key):d[key]=value(*labels)
 # Labelled explicit flights, without replacing richer parser output.
 if not d.get('flights'):
  d['flights']=[v.strip()[:500] for v in re.findall(r'^\s*(?:Voo(?: de ida| de volta)?|Trecho(?: aéreo)?|Aéreo)\s*:\s*([^\n]+)',text,re.I|re.M) if v.strip()][:50]
 prior=d.get('people',[])
 if d.pop('_generic_fallback',False):
  d['people']=extract_passenger_records(text,[])
  if not d['people']:d['people']=extract_passenger_records(text,prior)
 else:d['people']=extract_passenger_records(text,prior)
 d['people']=voucher_guest_list(text,d['people'])
 d['flights']=voucher_flight_details(text,d.get('flights',[]),d)
 if not d['people']:d['people']=[{'Nome':'','Nascimento':''}]
 return d

RESERVATION_DETAIL_FIELDS={'Operadora':'operadora','Hotel':'hotel','Endereço do hotel':'hotel_address','Localizador do hotel':'hloc','Quarto':'quarto','Regime':'regime','Check-in':'checkin','Check-out':'checkout','Localizador aéreo':'aloc','Seguro viagem':'protection','Política de cancelamento':'cancelamento'}
def existing_booking_view(data):
 """Combine persisted details and explicit legacy fields without fabricating services."""
 b=dict(data.get('Detalhes da reserva') or {}) if isinstance(data.get('Detalhes da reserva'),dict) else {}
 fields={'ref':'Localizador','dest':'Destino','operadora':'Operadora','ida':'Ida','volta':'Volta','total':'Valor','hotel':'Hotel','hloc':'Localizador do hotel','aloc':'Localizador aéreo','quarto':'Quarto','regime':'Regime','hotel_address':'Endereço do hotel','checkin':'Check-in','checkout':'Check-out','protection':'Seguro viagem','cancelamento':'Política de cancelamento'}
 for key,label in fields.items():
  if not b.get(key) and data.get(label):b[key]=data[label]
 flights=b.get('flights') or []
 if not isinstance(flights,list):flights=[str(flights)]
 air=data.get('Aéreo') or data.get('Voos')
 if air:
  for line in (air if isinstance(air,list) else str(air).splitlines()):
   if line and line not in flights:flights=list(flights)+[str(line)]
 b['flights']=flights
 services=list(b.get('services') or []) if isinstance(b.get('services'),list) else []
 manual=data.get('Serviços contratados') or data.get('Serviços')
 if isinstance(manual,list):services=merge_services(services,manual)
 elif manual:services=merge_services(services,[{'nome':line.strip()} for line in str(manual).splitlines() if line.strip()])
 # Legacy PDF integration stored the structured summary in a single note.
 for note in (data.get('Observações da confirmação'),data.get('Observações'),data.get('Observações originais')):
  if not isinstance(note,str):continue
  services=merge_services(services,extract_service_sections(note))
  if note.startswith('Hotel:') and ' | Aéreo:' in note:
   parts=note.split(' | ')
   h=parts[0][len('Hotel:'):].strip();a=parts[1][len('Aéreo:'):].strip()
   if h and not b.get('hotel'):b['hotel']=h.split(' / ',1)[0]
   if a and not b.get('aloc'):b['aloc']=a
   if len(parts)>2 and parts[2].strip() and not b.get('flights'):b['flights']=[x.strip() for x in parts[2].split(';') if x.strip()]
   if len(parts)>3 and not services:
    services=merge_services(services,[{'nome':x.split(' / ',1)[0].strip(),'localizador':x.split(' / ',1)[1].strip() if ' / ' in x else ''} for x in parts[3].split(';') if x.strip()])
   if len(parts)>4 and parts[4].strip() and not b.get('protection'):b['protection']=parts[4].strip()
 b['services']=merge_services([],services)
 for key in ('checkin','checkout'):
  b.setdefault(key+'_date',voucher_unique(voucher_date_parts(b.get(key,''))))
  b.setdefault(key+'_time',voucher_unique(voucher_time_parts(b.get(key,''))))
 if not b.get('people'):
  deps=data.get('Dependentes vinculados',[])
  b['people']=([{'Nome':data.get('Cliente')}] if data.get('Cliente') else [])+[dict(p) for p in deps if isinstance(p,dict) and p.get('Nome')] if isinstance(deps,list) else []
 return normalize_booking_details(b)

def preserve_booking_details(previous,d):
 old=remove_legacy_auto_cards(existing_booking_view(previous),d)
 result=dict(d)
 for key in ('hotel','hloc','aloc','operadora','quarto','regime','hotel_address','checkin','checkout','checkin_date','checkin_time','checkout_date','checkout_time','protection','cancelamento'):
  if not result.get(key) and old.get(key):result[key]=old[key]
 for key in ('checkin','checkout'):
  if result.get(key+'_date') or result.get(key+'_time'):result[key]=' '.join(x for x in (result.get(key+'_date',''),result.get(key+'_time','')) if x)
 result['services']=merge_services(old.get('services',[]),result.get('services',[]))
 result['hotel_details']=detail_merge(result.get('hotel_details',[]),old.get('hotel_details',[]),HOTEL_DETAIL_FIELDS,'hotel')
 result['flight_details']=detail_merge(result.get('flight_details',[]),old.get('flight_details',[]),FLIGHT_DETAIL_FIELDS,'flight')
 result['flights']=[flight_line_from_detail(f) for f in result['flight_details']] if result['flight_details'] else list(dict.fromkeys([str(v) for v in old.get('flights',[])+result.get('flights',[]) if v]))[:100]
 if not result.get('source_pages') and old.get('source_pages'):result['source_pages']=old['source_pages']
 if not result.get('voucher_notes') and old.get('voucher_notes'):result['voucher_notes']=old['voucher_notes']
 return result

# Native PDF extraction avoids the costly Python layout pass.
import threading
import time
_pdf_read_lock=threading.RLock()

def read_native_voucher_pdf(raw,allow_ocr=True):
 # MuPDF's native word extraction is substantially faster and uses less
 # memory than PDFMiner's character/object layout on complex vouchers.
 import pymupdf as fitz
 pages=[];native=[];first_words=[];ocr_count=0
 with _pdf_read_lock:
  with fitz.open(stream=raw,filetype='pdf') as doc:
   if doc.needs_pass:raise ValueError('PDF protegido por senha.')
   if len(doc)>30:raise ValueError('Limite de 30 páginas.')
   for index,page in enumerate(doc):
    words=page.get_text('words',sort=True)
    if len(words)>10000:raise ValueError('Página com texto acima do limite de leitura segura.')
    rows=[]
    for w in sorted(words,key=lambda x:(x[3],x[0])):
     if not rows or abs(w[3]-rows[-1][0])>3:rows.append((w[3],[w]))
     else:rows[-1][1].append(w)
    text='\n'.join(' '.join(w[4] for w in sorted(row,key=lambda w:w[0])) for _,row in rows)
    plain=page.get_text('text',sort=True)
    layout=[]
    for _,row in rows:
     parts=[];prev=None
     for w in sorted(row,key=lambda w:w[0]):
      if prev is not None:parts.append(' | ' if w[0]-prev[2]>max(12,(prev[3]-prev[1])*1.2) else ' ')
      parts.append(w[4]);prev=w
     layout.append(''.join(parts))
    layout='\n'.join(layout)
    if index==0:first_words=[dict(text=w[4],top=w[1],bottom=w[3],x0=w[0],x1=w[2]) for w in words]
    if allow_ocr and len(plain.strip())<70 and ocr_count<2:
     ocr_count+=1
     try:
      import pytesseract
      from PIL import Image
      langs=pytesseract.get_languages(config='')
      lang='por+eng' if 'por' in langs and 'eng' in langs else 'por' if 'por' in langs else 'eng' if 'eng' in langs else None
      if lang:
       scale=min(2.0,1800/max(page.rect.width,page.rect.height,1))
       pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csRGB,alpha=False)
       img=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
       try:
        recognized=pytesseract.image_to_string(img,lang=lang,timeout=8)
        if recognized.strip():text=plain=layout=recognized
       finally:img.close();del pix
     except Exception:pass
    pages.append(text);native.append(layout or plain)
    if sum(map(len,pages))>140000:raise ValueError('Voucher com texto acima do limite de leitura segura.')
 if not any(x.strip() for x in pages+native):raise ValueError('PDF sem texto legível. Verifique se o documento é protegido ou digitalizado.')
 return pages,native,first_words

def extract_booking_known(raw,pages_text=None,first_words=None):
 import re
 from datetime import date, datetime
 months={'jan':1,'fev':2,'mar':3,'abr':4,'mai':5,'jun':6,'jul':7,'ago':8,'set':9,'out':10,'nov':11,'dez':12}
 if pages_text is None:pages_text,_,first_words=read_native_voucher_pdf(raw,allow_ocr=False)
 pages=[re.sub(r'[ \t]+',' ',unicodedata.normalize('NFKC',re.sub(r'[\ue000-\uf8ff]','',v))).strip() for v in pages_text]
 if not any(p.strip() for p in pages):raise ValueError('PDF sem texto selecionável.')
 t='\n'.join(pages)
 def match(pattern,text=t):
  m=re.search(pattern,text,re.I|re.M)
  if not m:raise ValueError('Campo obrigatório não identificado: '+pattern)
  return m.group(1).strip()
 if re.search(r'RESUMO DA VIAGEM\s+ID\s*:',pages[0],re.I) and re.search(r'\bOrinter\b',t,re.I):
  ref=match(r'RESUMO DA VIAGEM\s+ID\s*:\s*(\d+)',pages[0]); total=match(r'Total com taxas e imp\.\s*R\$\s*([\d.]+,\d{2})',pages[0])
  ida,volta=[datetime.strptime(match(k+r':\s*(\d{2}/\d{2}/\d{4})',pages[0]),'%d/%m/%Y').date().isoformat() for k in ('CHECK-IN','CHECK-OUT')]
  hotel=match(r'^HOTEL\s*\n([^\n]+)',pages[0]); address=match(r'Endereço:\s*([^\n]+)',pages[0])
  people=[]
  # Extract passenger names and ages from their physical columns, including wrapped names.
  words=first_words or []
  header=next((w for w in words if w['text']=='NOME'),None);
  if header is None:
   h=next(w for w in words if w['text']=='PASSAGEIROS');header=next(w for w in words if w['text']=='N' and 0<w['top']-h['top']<45)
  age=next(w for w in words if w['text'] in ('IDADE','I') and abs(w['top']-header['top'])<5 and w['x0']>header['x0']+25); end=next(w['top'] for w in words if w['text'].startswith('POLÍTICA') and w['top']>header['top']); nw=[w for w in words if header['bottom']<w['top']<end and w['x0']<age['x0']-8]; aw=[w for w in words if header['bottom']<w['top']<end and abs(w['x0']-age['x0'])<20 and w['text'].isdigit()]
  for a in aw:
   own=[w for w in nw if min(aw,key=lambda z:abs(z['top']-w['top']))==a]; name=' '.join(w['text'] for w in sorted(own,key=lambda w:(round(w['top'],1),w['x0'])))
   if name:people.append({'Nome':name,'Nascimento':'','Idade':a['text']})
  if not people:raise ValueError('Passageiros não identificados.')
  ci=re.search(r'Inicio do check-in:\s*([^\n]+)',t,re.I); co=re.search(r'^Check-out\s*\n([^\n]+)',t,re.I|re.M)
  room=re.search(r'DESCRIÇÃO:\s*\n([^\n]+)',pages[0]); cancel=re.search(r'A partir de [^\n]+penalização\.',t)
  return dict(ref=ref,total=total.replace('.','').replace(',','.'),ida=ida,volta=volta,people=people,hotel=hotel,hloc='',aloc='',dest=address,flights=[],services=[],protection='',checkin=ci[1] if ci else '',checkout=co[1] if co else '',operadora='Orinter',quarto=room[1] if room else '',cancelamento=cancel[0] if cancel else '')
 if not re.search(r'Confirma[cç][aã]o\s*:\s*\d+',t,re.I):raise ValueError('Modelo não reconhecido. Número da confirmação não localizado.')
 ref=match(r'Confirma[cç][aã]o\s*:\s*(\d+)'); total=match(r'R\$\s*([\d.]+,\d{2})',pages[0])
 dates=re.findall(r'(\d{1,2})\s+([a-z]{3})\s+(20\d{2})\s+\d{1,2}h',pages[0],re.I)
 if len(dates)<2:raise ValueError('Datas de hospedagem não identificadas.')
 dates=dates[:2]
 ida,volta=[date(int(y),months[m.lower()],int(d)).isoformat() for d,m,y in dates]
 people=[]
 for n,kind,age,b in re.findall(r'^([^\n]+?)\s+(Adulto|Criança|Infantil|Bebê)\s+(\d+)\s+(\d{2}/\d{2}/\d{4})\s*$',t,re.M|re.I):
  item={'Nome':n.strip(),'Nascimento':datetime.strptime(b,'%d/%m/%Y').date().isoformat(),'Idade':age,'Tipo de passageiro':kind}
  if item not in people:people.append(item)
 if not people:raise ValueError('Passageiros não identificados.')
 hotel=match(r'Hospedagem Localizador:[^\n]+\n([^\n]+)',pages[0]); hloc=match(r'Hospedagem Localizador:\s*(\S+)',pages[0])
 air=next((p for p in pages if re.search(r'Aéreo Localizador:',p)), '')
 aloc=match(r'Aéreo Localizador:\s*(\S+)',air); flights=re.findall(r'(\d{2}:\d{2} [A-Z]{3}) Duração (\d{2}:\d{2} [A-Z]{3})',air); nums=re.findall(r'Voo Operado por\s*\n([^\n]+)',air)
 if len(flights)!=2 or len(nums)!=2:raise ValueError('Trechos aéreos não identificados.')
 dest=match(r'Brasil \(BR\) - \d+ \w+ (.+?) \([A-Z]{2}\)',air)
 services=[]
 service_pat=re.compile(r'^\s*(Pacote de serviços|Passeio) Localizador:\s*(\S+)\n(.+?)\nData de utilização:\s*(\d+) (\w+)(?: (20\d{2}))?',re.M|re.S)
 for pg in pages:
  for m in service_pat.finditer(pg):
   try:
    day,month=int(m[4]),months[m[5][:3].lower()];year=int(m[6] or ida[:4]);dt=date(year,month,day)
    if not m[6] and dt.isoformat()<ida:dt=date(year+1,month,day)
    when=dt.isoformat()
   except (ValueError,KeyError):when=''
   services.append({'nome':' '.join(m[3].split()),'categoria':service_category(m[1]+' '+m[3]),'localizador':m[2],'data':when})
 protection=re.search(r'Cobertura Cancelamento Involuntário de Viagem - R\$ [\d.,]+',t)
 hours=re.findall(r'\d{1,2}\s+[a-z]{3}\s+20\d{2}\s+(\d{1,2}h(?:\d{2})?)',pages[0],re.I)
 return dict(checkin=hours[0] if hours else '',checkout=hours[1] if len(hours)>1 else '',ref=ref,total=total.replace('.','').replace(',','.'),ida=ida,volta=volta,people=people,hotel=hotel,hloc=hloc,aloc=aloc,dest=dest,flights=[a+' → '+b+' | '+n for (a,b),n in zip(flights,nums)],services=services,protection=protection[0] if protection else '')

# Detailed booking objects are stored alongside the legacy summary fields.
# A flight, accommodation and contracted component have independent fields.
HOTEL_DETAIL_FIELDS=(
 ('nome','Hotel / hospedagem','text'),('localizador','Localizador do hotel','text'),
 ('endereco','Endereço completo','text'),('quarto','Apartamento / categoria','text'),
 ('regime','Regime de alimentação','text'),('noites','Noites','text'),
 ('checkin_date','Data de check-in','date'),('checkin_time','Horário de check-in','time'),
 ('checkout_date','Data de check-out','date'),('checkout_time','Horário de check-out','time'),
 ('contato','Telefones do hotel','text'),('extras','Extras / facilidades inclusas','text'),
 ('politica','Política da hospedagem','textarea'),('observacoes','Informações adicionais','textarea'),
)
FLIGHT_DETAIL_FIELDS=(
 ('trecho','Trecho (ida, volta ou conexão)','text'),('companhia','Companhia aérea','text'),('numero','Número do voo','text'),
 ('localizador','Localizador / bilhete','text'),('origem','Aeroporto de origem','text'),('destino','Aeroporto de destino','text'),
 ('saida_data','Data de saída','date'),('saida_hora','Horário de saída','time'),
 ('chegada_data','Data de chegada','date'),('chegada_hora','Horário de chegada','time'),
 ('bagagem','Bagagem','text'),('classe','Classe / tarifa','text'),('status','Situação','text'),
 ('apresentacao','Horário e local de apresentação','text'),('observacoes','Observações / datas a conferir','textarea'),
)

def structured_detail_clean(obj,fields):
 if not isinstance(obj,dict):return {}
 out={}
 for key,_,typ in fields:
  v=str(obj.get(key) or '').strip()
  if typ=='date':v=passenger_date(v)
  if typ=='time':v=voucher_unique(voucher_time_parts(v))
  if v:out[key]=v[:5000 if typ=='textarea' else 500]
 return out

def detail_merge(old,new,fields,kind):
 # Merge only unambiguous identical items, not hotels/flights with the same
 # name/number on distinct dates or with conflicting identifiers.
 out=[]
 for raw in list(old or [])+list(new or []):
  x=structured_detail_clean(raw,fields)
  if not x:continue
  if kind=='hotel':
   identity=lambda a: bool(x.get('nome') and a.get('nome') and crm_norm(x['nome'])==crm_norm(a['nome'])) and all(not a.get(k) or not x.get(k) or crm_norm(a[k])==crm_norm(x[k]) for k in ('localizador','checkin_date','checkout_date','quarto'))
  else:
   identity=lambda a: bool((x.get('numero') and a.get('numero') and crm_norm(x['numero']).replace(' ','')==crm_norm(a['numero']).replace(' ','')) or (x.get('origem') and x.get('destino') and a.get('origem')==x['origem'] and a.get('destino')==x['destino'] and x.get('saida_hora') and a.get('saida_hora')==x['saida_hora'])) and all(not a.get(k) or not x.get(k) or crm_norm(a[k])==crm_norm(x[k]) for k in ('saida_data','saida_hora','origem','destino'))
  matches=[a for a in out if identity(a)]
  if len(matches)==1:
   for k,v in x.items():
    if not matches[0].get(k):matches[0][k]=v
   if x.get('observacoes') and x['observacoes'] not in matches[0].get('observacoes',''):
    matches[0]['observacoes']=(matches[0].get('observacoes','')+'\n'+x['observacoes']).strip()[:5000]
  elif x not in out:out.append(x)
 return out[:100]

def flight_detail_from_line(line):
 import re
 s=str(line or '').strip();o={}
 if not s:return {}
 labels={
 'trecho':r'trecho|dire[cç][aã]o','companhia':r'companhia(?: a[eé]rea)?|airline|operado por','numero':r'voo|n(?:[úu]mero|[º°]) do voo|flight',
 'localizador':r'localizador(?: a[eé]reo)?|bilhete','origem':r'origem|aeroporto de origem','destino':r'destino|aeroporto de destino',
 'saida_data':r'data de sa[ií]da|data de embarque','saida_hora':r'hor[aá]rio de sa[ií]da|hora de sa[ií]da',
 'chegada_data':r'data de chegada|data de desembarque','chegada_hora':r'hor[aá]rio de chegada|hora de chegada',
 'bagagem':r'bagagem','classe':r'classe|tarifa','status':r'situa[cç][aã]o|status','apresentacao':r'apresenta[cç][aã]o','observacoes':r'observa[cç][õo]es'}
 for part in s.split('|'):
  part=part.strip()
  if re.fullmatch(r'ida|volta|retorno|conex[aã]o',part,re.I):o['trecho']=part.title();continue
  m=re.match(r'^(Sa[ií]da|Chegada)\s*:\s*(.+)',part,re.I)
  if m:
   side='saida' if crm_norm(m[1])=='saida' else 'chegada';x=m[2]
   dates=voucher_date_parts(x);times=voucher_time_parts(x);airports=re.findall(r'\b[A-Z]{3}\b',x)
   if dates:o[side+'_data']=dates[0]
   if times:o[side+'_hora']=times[0]
   if airports:o['origem' if side=='saida' else 'destino']=airports[-1]
   continue
  for key,pat in labels.items():
   m=re.match(r'^(?:'+pat+r')\s*:\s*(.+)$',part,re.I)
   if m:o[key]=m[1].strip();break
 pair=re.search(r'(\d{1,2}:\d{2})\s+([A-Z]{3}).*?(\d{1,2}:\d{2})\s+([A-Z]{3})',s)
 if pair:
  for k,v in zip(('saida_hora','origem','chegada_hora','destino'),pair.groups()):o.setdefault(k,v)
 if not o.get('companhia'):
  m=re.search(r'\b'+AIRLINE_NAMES+r'\b',s,re.I)
  if m:o['companhia']=m[0]
 if not o.get('numero'):
  m=re.search(r'\b(?:voo|flight)\s*[:#-]?\s*((?:[A-Z0-9]{2}\s*)?\d{2,5}[A-Z]?)\b',s,re.I)
  if m:o['numero']=m[1]
 if not o or not (o.get('numero') or o.get('origem') or o.get('saida_hora')):return {'observacoes':s[:5000]} if s else {}
 # Preserve textual details that could not be assigned without guessing.
 if not o.get('observacoes'):o['observacoes']=s
 return structured_detail_clean(o,FLIGHT_DETAIL_FIELDS)

def legacy_hotel_detail(d):
 return structured_detail_clean({'nome':d.get('hotel'),'localizador':d.get('hloc'),'endereco':d.get('hotel_address'),'quarto':d.get('quarto'),'regime':d.get('regime'),'checkin_date':d.get('checkin_date'),'checkout_date':d.get('checkout_date'),'checkin_time':d.get('checkin_time'),'checkout_time':d.get('checkout_time')},HOTEL_DETAIL_FIELDS)

def flight_line_from_detail(f):
 fields=[f.get('trecho','')]
 for label,datekey,timekey,airport in [('Saída','saida_data','saida_hora','origem'),('Chegada','chegada_data','chegada_hora','destino')]:
  value=' '.join(f[k] for k in (datekey,timekey,airport) if f.get(k))
  if value:fields.append(label+': '+value)
 for k,label in [('companhia','Companhia'),('numero','Voo'),('localizador','Localizador'),('bagagem','Bagagem'),('classe','Classe'),('status','Situação')]:
  if f.get(k):fields.append(label+': '+f[k])
 return ' | '.join(v for v in fields if v) or str(f.get('observacoes',''))[:500]

def normalize_booking_details(d):
 d=dict(d)
 if not isinstance(d.get('hotel_details'),list) or (not d['hotel_details'] and d.get('hotel')):
  h=legacy_hotel_detail(d);d['hotel_details']=[h] if h else []
 if not isinstance(d.get('flight_details'),list) or (not d['flight_details'] and d.get('flights')):
  d['flight_details']=[f for row in d.get('flights',[]) for f in [flight_detail_from_line(row)] if f]
 return d

def detailed_booking_form(form,d):
 def cards(prefix,fields):
  arrays={k:form.getlist(prefix+'_'+k) for k,_,_ in fields}
  counts={len(x) for x in arrays.values()}
  if len(counts)!=1 or max(counts or {0})>100:raise ValueError('Lista de serviços detalhados inválida.')
  out=[]
  for i in range(next(iter(counts),0)):
   raw={k:vals[i] for k,vals in arrays.items()}
   row=structured_detail_clean(raw,fields)
   for key,_,typ in fields:
    if typ in ('date','time') and raw[key] and not row.get(key):raise ValueError('Confira datas e horários de cada serviço.')
   if row:out.append(row)
  return out
 d['hotel_details']=cards('hotelcard',HOTEL_DETAIL_FIELDS);d['flight_details']=cards('flightcard',FLIGHT_DETAIL_FIELDS)
 if d['hotel_details']:
  h=d['hotel_details'][0]
  for key,value in [('hotel','nome'),('hloc','localizador'),('hotel_address','endereco'),('quarto','quarto'),('regime','regime'),('checkin_date','checkin_date'),('checkin_time','checkin_time'),('checkout_date','checkout_date'),('checkout_time','checkout_time')]:d[key]=h.get(value,'')
 else:
  for key in ('hotel','hloc','hotel_address','quarto','regime','checkin_date','checkin_time','checkout_date','checkout_time'):d[key]=''
 for key in ('checkin','checkout'):d[key]=' '.join(x for x in (d.get(key+'_date'),d.get(key+'_time')) if x)
 for h in d['hotel_details']:
  if h.get('checkin_date') and h.get('checkout_date') and h['checkin_date']>h['checkout_date']:raise ValueError('Confira as datas de cada hotel.')
 d['flights']=[flight_line_from_detail(f) for f in d['flight_details']]
 d['voucher_notes']=form.get('voucher_notes',str(d.get('voucher_notes') or '')).strip()[:12000]
 return d

def cativa_voucher_detail(pages):
 """Cativa voucher layout: scope localizers, passenger tables, and components
 by their printed headings. A repeated booking is not a separate hotel."""
 import re
 alltext='\n'.join(pages)
 if not (re.search(r'\bCATIVA\s+OPERADORA\b',alltext,re.I) and re.search(r'(?im)^\s*VOUCHER\s*$',alltext) and re.search(r'(?im)^\s*Localizador\s*:',alltext)):return None
 people=[];hotels=[];flights=[];services=[];notes=[];warnings=[];aloc='';counter='';presentation='';direction='';status='';dest='';hname='';reservation=''
 def addperson(p):
  same=[x for x in people if crm_norm(x['Nome'])==crm_norm(p['Nome'])]
  if len(same)==1:
   for k,v in p.items():
    if v and not same[0].get(k):same[0][k]=v
    elif v and same[0].get(k)!=v:warnings.append('Dados distintos em diferentes fichas de passageiro: confira os dados individuais.')
  else:people.append(p)
 def lines_of(text):return [re.sub(r'[\ue000-\uf8ff]','',x).strip() for x in text.splitlines() if x.strip()]
 def unique_dates(s):return voucher_unique(voucher_date_parts(s))
 def service_pack(block,pg):
  # The uppercase product title stops at the printed quantity/date row.
  lines=lines_of(block)
  countrow=next((i for i,x in enumerate(lines) if re.match(r'^\d+\s+(?:Adultos?|Crian[cç]as?|Pax)\b',x,re.I) and voucher_date_parts(x)),None)
  if countrow is None or countrow==0:return
  name=' '.join(lines[:countrow]).strip()
  if len(name)>500:return
  quantity=re.sub(VOUCHER_DATE_RE,'',lines[countrow],flags=re.I).strip(' |')
  date_package=unique_dates(lines[countrow]);provider='';phone=''
  for i,x in enumerate(lines[:countrow+6]):
   if re.match(r'^Fornecedor\s*:',x,re.I):
    value=re.sub(r'^Fornecedor\s*:\s*','',x,flags=re.I)
    value=re.sub(r'WhatsApp\s*:\s*','',value,flags=re.I).strip()
    if not value and i+1<len(lines):value=lines[i+1]
    m=re.search(r'\(\d{2}\)\s*[\d -]{7,}|\b\d{2}\s+\d{4,5}[- ]?\d{4}\b',value)
    if m:provider=value[:m.start()].strip();phone=m[0].strip()
    else:provider=value
    break
  if re.search(r'COBERTURA\s+CANCELAMENTO|PROTE[CÇ][AÃ]O\s+DE\s+CANCELAMENTO',name,re.I):
   coverage=re.search(r'R\$\s*[\d.,]+',name)
   services.append(dict(nome=name,categoria='Proteção de cancelamento',data=date_package,participantes=quantity,fornecedor=provider,contato=phone,cobertura=coverage[0] if coverage else '',detalhes='Proteção contratada; o limite de cobertura não é o preço da venda. Consulte os termos originais.\n'+'\n'.join(lines[countrow+1:])[:3600]))
   return
  # Included components are documented explicitly. Do not interpret the
  # package's date as the date of each individual excursion.
  idx=next((i for i,x in enumerate(lines) if re.match(r'^O que inclui\s*:',x,re.I)),None)
  components=[]
  if idx is not None:
   for x in lines[idx+1:]:
    if re.match(r'^(?:Transfer|Traslado|Passeio|Excurs[aã]o|Ingresso)\b',x,re.I) and len(x)<180 and not re.search(r'\b(?:ter[aá]|ser[aá]|realizado|panor[aâ]mico pela)\b',x,re.I):
     components.append(x)
    else:break
  common=dict(fornecedor=provider,contato=phone,participantes=quantity,pacote=name,data_pacote=date_package)
  if components:
   desc='\n'.join(lines)
   departure=re.search(r'Hor[aá]rio de sa[ií]da:\s*([^\n]+)',desc,re.I)
   ret=re.search(r'Hor[aá]rio de sa[ií]da da praia:\s*([^\n]+)',desc,re.I)
   conditional='Dia a confirmar no destino' if re.search(r'dia ser[aá] confirmado',desc,re.I) else ''
   for comp in components:
    cat='Traslado' if re.match(r'^(?:Transfer|Traslado)',comp,re.I) else 'Passeio'
    item=dict(common,nome=comp,categoria=cat,detalhes='Incluído no pacote. A data individual não foi informada; confira com o fornecedor.')
    if cat=='Traslado' and '/' in comp:
     origin,destination=comp.split('/',1);item['origem_servico']=re.sub(r'^Transfer\s+','',origin,flags=re.I).strip();item['destino_servico']=destination.strip()
    if cat=='Passeio':
     item['janela_horario']=('Saída: '+departure[1] if departure else '')+(' | Retorno: '+ret[1] if ret else '')
     item['situacao_servico']=conditional
     item['duracao']='2 a 2h30 (parte panorâmica)' if re.search(r'dura[cç][aã]o de 2 horas',desc,re.I) else ''
     item['tipo_atendimento']='Regular / compartilhado' if re.search(r'base regular',desc,re.I) else ''
     item['detalhes']='\n'.join(lines[idx+1:])[:4000]
    services.append(item)
  else:services.append(dict(common,nome=name,categoria=service_category(name),data=date_package,detalhes='\n'.join(lines[countrow+1:])[:4000]))
 for pg,text in enumerate(pages,1):
  lines=lines_of(text)
  if not reservation:
   m=re.search(r'(?im)^\s*ID\s*:\s*([\w-]+)',text)
   if m:reservation=m[1]
  # Passenger rows can repeat in a service, room and ticket. Only explicitly
  # labelled passenger tables contribute personal details.
  table=False;header=''
  for line in lines:
   if re.match(r'^Passageiros\s*(?:$|ETK|Faixa)',line,re.I):table=True;header=line;continue
   if table and re.match(r'^Nome\s*:',line,re.I):header=line;continue
   if table and re.match(r'^(?:POL[IÍ]TICAS|INFORMA[CÇ][ÕO]ES GERAIS|Fornecedor|Localizador|Servi[cç]os|Emerg[eê]ncias)\b',line,re.I):table=False
   if not table:continue
   m=re.match(r'^(.+?)\s+(\d{2}/\d{2}/\d{4})\s*\|\s*(\d{1,3})\s*anos?\s*(.*?)\s+(Adult[oa]|Crian[cç]a|Infantil|Beb[eê])(?:\s+(.*))?\s*$',line,re.I)
   if not m:continue
   name=voucher_guest_name(m[1])
   if not name:continue
   p={'Nome':name,'Nascimento':passenger_date(m[2]),'Idade':m[3],'Tipo de passageiro':m[5].title()}
   tail=m[4].strip();after=(m[6] or '').strip();allvalues=tail+' '+after
   if re.search(r'\bCPF\b',header+' '+allvalues,re.I):
    cpfs=re.findall(r'(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)',allvalues)
    if len(set(cpfs))==1:
     p['CPF']=passenger_value('CPF',cpfs[0]);tail=tail.replace(cpfs[0],'').strip()
   # Passport values require a labeled field or an unambiguous passport
   # column with a single alphanumeric token. Never reuse a ticket number.
   passm=re.search(r'Passaporte\s*:\s*([A-Z0-9]{5,12})\b',allvalues,re.I)
   if not passm and re.search(r'\bPassaporte\b',header,re.I):
    candidates=re.findall(r'\b[A-Z]{1,3}\d{4,9}\b',allvalues,re.I)
    if len(set(candidates))==1:p['Passaporte']=candidates[0].upper();tail=tail.replace(candidates[0],'').strip()
   elif passm:p['Passaporte']=passm[1].upper();tail=tail.replace(passm[0],'').strip()
   validity=re.search(r'Validade (?:do passaporte)?\s*:\s*(\d{2}/\d{2}/\d{4})',allvalues,re.I)
   if validity:p['Validade do passaporte']=passenger_date(validity[1]);tail=tail.replace(validity[0],'').strip()
   if re.search(r'E[- ]?ticket|ETK|Bilhete',header,re.I) and re.fullmatch(r'\d{12,16}',tail):p['Bilhete aéreo']=tail
   elif re.search(r'Tipo de quarto|Quarto',header,re.I) and tail:p['Quarto individual']=tail
   addperson(p)
  # Lodging locally precedes its passenger list and hotel-specific policies.
  for i,line in enumerate(lines):
   m=re.match(r'^Localizador\s*:\s*(\S+)\s*(Hospedagem)?$',line,re.I)
   if not m:continue
   if not m[2] and (i+1>=len(lines) or not re.fullmatch(r'Hospedagem',lines[i+1],re.I)):continue
   start=i+1 if m[2] else i+2
   if start>=len(lines):continue
   hotel=lines[start];h={'nome':hotel,'localizador':m[1]}
   block=[]
   for x in lines[start+1:]:
    if re.match(r'^(?:INFORMA[CÇ][ÕO]ES GERAIS|Localizador\s*:|Bilhete a[eé]reo)',x,re.I):break
    block.append(x)
   for j,x in enumerate(block):
    if re.match(r'^(?:Apartamento|Quarto)\s*\d+',x,re.I):
     h['endereco']=' '.join(block[:j]);n=re.search(r'(\d+)\s+Noites?',x,re.I)
     if n:h['noites']=n[1]
    if re.match(r'^(?:Lateral|Luxo|Standard|Superior|Su[ií]te|Deluxe|Vista|Quarto)\b',x,re.I) and re.search(r'Check-in',x,re.I):h['quarto']=re.split(r'Check-in',x,flags=re.I)[0].strip()
    if re.search(r'Check-out',x,re.I) and re.search(r'Caf[eé] da manh[ãa]|All Inclusive|Meia Pens[ãa]o|Pens[ãa]o Completa|Somente hospedagem',x,re.I):h['regime']=re.split(r'Check-out',x,flags=re.I)[0].strip()
    for key,lab in [('checkin','Check[ -]?in'),('checkout','Check[ -]?out')]:
     labmatch=re.search(lab+r'\s*:\s*(.*?)(?=Check[ -]?(?:in|out)\s*:|$)',x,re.I)
     if labmatch:
      ds=voucher_date_parts(labmatch[1]);ts=voucher_time_parts(labmatch[1])
      if ds and not h.get(key+'_date'):h[key+'_date']=ds[0]
      if ts and not h.get(key+'_time'):h[key+'_time']=ts[0]
    if re.match(r'^Telefones para contato com o hotel',x,re.I):
     phones=[v for v in block[j+1:j+5] if re.match(r'^(?:COMERCIAL|TELEFONE|RECEP[CÇ][AÃ]O)\s*:',v,re.I)]
     if phones:h['contato']=' | '.join(phones)
    if re.match(r'^Extras\s*:',x,re.I) and j+1<len(block):h['extras']=block[j+1]
    if re.match(r'^Condi[cç][õo]es gerais',x,re.I):
     policy=[]
     for v in block[j+1:]:
      if re.match(r'^(?:Extras|Passageiros|INFORMA[CÇ][ÕO]ES GERAIS|Telefones|Outras Pol[ií]ticas)\b',v,re.I):break
      policy.append(v)
     h['politica']=' '.join(policy)[:1500]
   description=[]
   begin=next((j for j,x in enumerate(block) if re.fullmatch(r'Outras Pol[ií]ticas',x,re.I)),None)
   if begin is not None:
    for v in block[begin+1:]:
     if re.match(r'^(?:Telefones|Condi[cç][õo]es gerais|Extras|Passageiros|INFORMA[CÇ][ÕO]ES GERAIS)\b',v,re.I):break
     description.append(v)
   if description:h['observacoes']=' '.join(description)[:5000]
   hotels=detail_merge(hotels,[h],HOTEL_DETAIL_FIELDS,'hotel')
  # Ticket locator is explicit and may be repeated in a continuation page.
  for i,line in enumerate(lines):
   if re.match(r'^Localizador\s*:',line,re.I) and ('bilhete aereo' in crm_norm(line) or (i+1<len(lines) and 'bilhete aereo' in crm_norm(lines[i+1]))):
    value=re.sub(r'^Localizador\s*:\s*','',line,flags=re.I);value=re.sub(r'Bilhete a[eé]reo','',value,flags=re.I)
    aloc=' | '.join(dict.fromkeys(x.strip() for x in value.split('|') if x.strip()))
   if re.match(r'^Apresenta[cç][aã]o\s*:',line,re.I):
    presentation=re.sub(r'^Apresenta[cç][aã]o\s*:\s*','',line,flags=re.I)
    m=re.search(r'BALC[AÃ]O\s*:\s*([^|]+)',line,re.I)
    if m:counter=m[1].strip()
   if re.match(r'^(?:IDA|VOLTA)\b',line,re.I):
    direction=line.split()[0].title();status='Confirmado' if re.search(r'\bconfirmado\b',line,re.I) else ''
    if direction=='Ida':
     m=re.search(r'at[eé]\s+(.+?)\s*\([A-Z]{3}\)',line,re.I)
     if m:dest=m[1].strip()
   # Each table row has its own number, date, route, clocks and baggage.
   m=re.fullmatch(r'(?:(.*?)\s+)?((?:[A-Z]{2}\s*)?\d{2,5})\s+(\d{1,2}/\d{2}/\d{4})\s+\(([A-Z]{3})\)\s+\(([A-Z]{3})\)\s+(\d{1,2}:\d{2})\s+(\d{1,2}:\d{2})(?:\s+(.*))?',line)
   if m and direction and aloc:
    entry=dict(trecho=direction,companhia=(m[1] or counter).strip(),numero=m[2],localizador=aloc,origem=m[4],destino=m[5],saida_data=unique_dates(m[3]),saida_hora=m[6],chegada_hora=m[7],bagagem=m[8] or '',status=status,observacoes='Data de chegada não indicada na tabela; conferir no bilhete.')
    if direction=='Ida' and presentation:entry['apresentacao']=presentation
    # The printed departure date and clocks allow a suggested arrival day
    # for these domestic airports in the same civil time zone. Mark this as
    # an inference, not a date read from the PDF.
    same_zone={'GRU','CGH','VCP','FOR','REC','NAT','JPA','MCZ','SSA','BSB','CNF','GIG','SDU','POA','FLN','CWB','VIX','AJU','THE','SLZ'}
    if m[4] in same_zone and m[5] in same_zone and entry['saida_data']:
     from datetime import timedelta
     entry['chegada_data']=(date.fromisoformat(entry['saida_data'])+timedelta(days=int(m[7]<m[6]))).isoformat()
     entry['observacoes']='Data de chegada sugerida pelos horários do trecho (não consta na tabela); confira no bilhete.'
    flights=detail_merge(flights,[entry],FLIGHT_DETAIL_FIELDS,'flight')
  # Service sections in this voucher are headed by the standalone "Serviços".
  for i,x in enumerate(lines):
   if not re.fullmatch(r'Servi[cç]os',x,re.I):continue
   block=[]
   for l in lines[i+1:]:
    if re.match(r'^(?:Passageiros|INFORMA[CÇ][ÕO]ES GERAIS|Localizador\s*:)',l,re.I):break
    block.append(l)
   service_pack('\n'.join(block),pg)
  for i,x in enumerate(lines):
   if re.fullmatch(r'Emerg[eê]ncias',x,re.I):notes.append('Emergências — página '+str(pg)+'\n'+'\n'.join(lines[i+1:])[:3500])
 if not (hotels or flights or services or people):return None
 h=hotels[0] if hotels else {};ida=next((f.get('saida_data') for f in flights if f.get('trecho')=='Ida' and f.get('saida_data')),h.get('checkin_date',''));volta=next((f.get('saida_data') for f in flights if f.get('trecho')=='Volta' and f.get('saida_data')),h.get('checkout_date',''))
 # The PDF is a voucher, not an invoice. Only a labelled reservation total
 # (not a service price/coverage) may supply the sale value.
 total=''
 m=re.search(r'(?im)^\s*(?:Valor total da reserva|Total da reserva|Valor total do pacote)\s*:\s*(?:R\$\s*)?([\d.]+,\d{2})\s*$',alltext)
 if m:total=m[1].replace('.','').replace(',','.')
 if not dest and h.get('endereco') and ' - ' in h['endereco']:dest=h['endereco'].rsplit(' - ',1)[-1]
 protection=next((x['nome'] for x in services if x['categoria']=='Proteção de cancelamento'),'')
 return dict(ref=reservation,total=total,dest=dest,ida=ida,volta=volta,people=people or [{'Nome':'','Nascimento':''}],hotel=h.get('nome',''),hloc=h.get('localizador',''),hotel_address=h.get('endereco',''),quarto=h.get('quarto',''),regime=h.get('regime',''),aloc=aloc,operadora='Cativa Operadora',hotel_details=hotels,flight_details=flights,flights=[flight_line_from_detail(f) for f in flights],services=merge_services([],services),protection=protection,cancelamento=h.get('politica',''),checkin_date=h.get('checkin_date',''),checkin_time=h.get('checkin_time',''),checkout_date=h.get('checkout_date',''),checkout_time=h.get('checkout_time',''),checkin=' '.join(x for x in (h.get('checkin_date'),h.get('checkin_time')) if x),checkout=' '.join(x for x in (h.get('checkout_date'),h.get('checkout_time')) if x),voucher_notes='\n\n'.join(notes),voucher_detail_warning=' '.join(dict.fromkeys(warnings)),voucher_total_missing=not bool(total),voucher_reader_format='cativa-detalhado-v1')

def scoped_voucher_blocks(pages):
 """Read explicit headings, preserving separate service text and page context.
 Unknown/policy content remains in the source viewer, never a booked service."""
 import re
 result=[]
 for page in pages:
  kind='reserva';current=[]
  def finish():
   if current:result.append((kind,'\n'.join(current)))
  for line in str(page).splitlines():
   value=re.sub(r'[\ue000-\uf8ff]','',line).strip()
   if not value:continue
   new=None
   if re.match(r'^(?:Pol[ií]ticas?|Termos e condi[cç][õo]es|Informa[cç][õo]es gerais|Observa[cç][õo]es gerais|Regras e condi[cç][õo]es)\s*(?:[:/].*)?$',value,re.I):new='condicoes'
   elif re.match(r'^(?:Hospedagem|Hotel|Acomoda[cç][aã]o|Nome do hotel)(?:\s*$|\s*:|\s+Localizador\s*:)',value,re.I):new='hotel'
   elif re.match(r'^(?:A[ée]reo|Bilhete a[eé]reo|Voos?|Trechos a[eé]reos)(?:\s*$|\s*:|\s+Localizador\s*:)|^(?:Voo de (?:ida|volta)|Trecho \d+)\s*:',value,re.I):new='flight'
   elif re.match(r'^(?:Passageiros|H[oó]spedes|Viajantes|Guest names|Lista de passageiros)(?:\s*$|\s*:|\s+Faixa|\s+ETK|\s+Nome)',value,re.I):new='people'
   elif re.match(r'^(?:Servi[cç]os(?: contratados| inclu[ií]dos)?|Outros servi[cç]os|Pacote de servi[cç]os|Passeio|Transfer|Traslado|Seguro viagem|Ingresso|Excurs[aã]o)(?:\s*$|\s*:|\s+Localizador\s*:)',value,re.I):new='services'
   if new and new!=kind:
    finish();kind=new;current=[]
   # Two consecutive explicit hotel headings usually delimit different
   # accommodations (not header+name).
   elif new=='hotel' and kind=='hotel' and len(current)>3 and re.match(r'^(?:Hotel|Nome do hotel)\s*:',value,re.I):
    finish();current=[]
   current.append(value)
  finish()
 return result

def generic_scoped_details(d,pages,known=False):
 import re
 blocks=scoped_voucher_blocks(pages);hrows=[]
 for kind,text in blocks:
  if kind!='hotel':continue
  h=voucher_hotel_details({},text)
  name=h.get('hotel')
  if not name:continue
  h['hotel_address']=voucher_unique(voucher_label_values(text,r'Endere[cç]o(?: do hotel)?|Address'))
  h['hloc']=voucher_unique(voucher_label_values(text,r'Localizador do hotel|Hospedagem Localizador|Hotel Localizador'))
  h['quarto']=voucher_unique(voucher_label_values(text,r'Quarto(?: / categoria)?|Categoria do quarto|Tipo de quarto'))
  h['regime']=voucher_unique(voucher_label_values(text,r'Regime(?: de alimenta[cç][aã]o)?|Alimenta[cç][aã]o'))
  row=legacy_hotel_detail(h)
  if row:hrows.append(row)
 if hrows:
  # Known supplier parser has already identified exact primary lodging fields,
  # but only merge them with the same hotel, never a second property's dates.
  old=legacy_hotel_detail(d)
  if known and old and any(crm_norm(h.get('nome'))==crm_norm(old.get('nome')) for h in hrows):
   hrows=detail_merge([old],hrows,HOTEL_DETAIL_FIELDS,'hotel')
  else:hrows=detail_merge([],hrows,HOTEL_DETAIL_FIELDS,'hotel')
  d['hotel_details']=hrows
  if not known:
   h=hrows[0]
   for k,v in [('hotel','nome'),('hloc','localizador'),('hotel_address','endereco'),('quarto','quarto'),('regime','regime'),('checkin_date','checkin_date'),('checkin_time','checkin_time'),('checkout_date','checkout_date'),('checkout_time','checkout_time')]:d[k]=h.get(v,'')
   for k in ('checkin','checkout'):d[k]=' '.join(v for v in (d.get(k+'_date'),d.get(k+'_time')) if v)
 elif known:d['hotel_details']=[legacy_hotel_detail(d)] if legacy_hotel_detail(d) else []
 # Only obtain the agency/booking operator from a primary reservation field.
 if not known:
  summaries='\n'.join(t for k,t in blocks if k=='reserva')
  op=voucher_label_values(summaries,r'Operadora(?: de turismo)?|Tour operator')
  d['operadora']=voucher_unique(op)
  dest=voucher_label_values(summaries,r'Destino(?: da viagem)?')
  d['dest']=voucher_unique(dest)
  # Do not interpret a hotel/service locator as the global booking number.
  ref=voucher_label_values(summaries,r'Reserva|Confirma[cç][aã]o|Localizador(?: da reserva)?|ID')
  if ref:
   values=[re.match(r'^[\w-]+',v)[0] for v in ref if re.match(r'^[\w-]+',v)]
   d['ref']=voucher_unique(values)
  else:d['ref']=''
  # Prefer a bare explicit booking total; service/insurance amounts are not totals.
  matches=re.findall(r'(?im)^\s*(?:Valor total(?: da reserva| do pacote)?|Total da reserva|Total com taxas e imp\.)\s*:?\s*(?:R\$\s*)?([\d.]+,\d{2})\s*$',summaries)
  if matches:d['total']=voucher_unique(matches).replace('.','').replace(',','.')
  else:d['total']=''
  d['voucher_total_missing']=not bool(d['total'])
  pblocks=[t for k,t in blocks if k=='people']
  if pblocks:
   scoped=[]
   for text in pblocks:scoped=voucher_guest_list(text,extract_passenger_records(text,scoped))
   if scoped:d['people']=scoped
  fblocks=[t for k,t in blocks if k=='flight']
  if fblocks:
   rows=voucher_flight_details('\n'.join(fblocks),[],d)
   if rows:d['flights']=rows
 return normalize_booking_details(d)

def remove_legacy_auto_cards(old,new):
 # On re-reading the identical Cativa document, drop only unchanged cards
 # that the earlier parser automatically generated (e.g. itinerary prose).
 # Preserve anything manually edited or added, and all original documents.
 import re
 if new.get('voucher_reader_format')!='cativa-detalhado-v1' or old.get('voucher_reader_format')=='cativa-detalhado-v1':return old
 oldtext=old.get('source_text','');newtext=new.get('source_text','')
 if not oldtext or not newtext or ' '.join(oldtext.split())!=' '.join(newtext.split()):return old
 old=dict(old);auto=extract_service_sections(oldtext,old.get('ida',''),old.get('volta',''))
 old['services']=[x for x in old.get('services',[]) if normalize_service(x) not in auto]
 # Only exclude a redundant "Apresentação" line if it came from the exact
 # same source and is not a full flight.
 old['flights']=[x for x in old.get('flights',[]) if not (re.match(r'^Apresenta[cç][aã]o\s*:',str(x),re.I) and str(x) in oldtext)]
 old['flight_details']=[x for x in old.get('flight_details',[]) if not (not x.get('numero') and re.match(r'^Apresenta[cç][aã]o\s*:',x.get('observacoes',''),re.I))]
 return old

def complete_detailed_voucher(d,pages):
 d=normalize_booking_details(d)
 d['source_pages']=[{'pagina':i,'texto':str(p)} for i,p in enumerate(pages,1)]
 d['source_text']='\n\n'.join(str(p) for p in pages)[:140000]
 return d


# Adaptive voucher fields: recognize the actual section/column labels rather
# than positional guesses. Each row belongs to one traveler or one service.
ADAPTIVE_ALIASES={
 'people':{
  'Nome':'nome|nome completo|nome do passageiro|nome do hospede|passageiro|hospede|viajante|passenger|passenger name|guest name|full name|name',
  'Nascimento':'nascimento|data de nascimento|data nascimento|dt nascimento|dt nasc|birth date|date of birth|dob',
  'CPF':'cpf|numero do cpf|cpf do passageiro','Passaporte':'passaporte|numero do passaporte|passport|passport number|no passaporte',
  'Validade do passaporte':'validade do passaporte|passport expiry|passport expiration','Tipo de passageiro':'categoria|tipo|tipo de passageiro|passenger type',
  'Bilhete aéreo':'bilhete|bilhete aereo|e-ticket|eticket|ticket number','Localizador individual':'localizador individual|pnr individual'
 },
 'hotel':{
  'nome':'hotel|nome do hotel|nome da hospedagem|hospedagem|propriedade|hotel name|property name|accommodation name|accommodation',
  'endereco':'endereco|endereco completo|endereco da hospedagem|endereco do hotel|address|hotel address',
  'quarto':'quarto|tipo de quarto|categoria do quarto|categoria|tipo de acomodacao|tipo de apartamento|acomodacao|apartamento|room type|room|room category',
  'regime':'regime|regime alimentar|regime de alimentacao|alimentacao|plano alimentar|meal plan|board|board basis|pension|meal',
  'checkin':'check-in|check in|checkin|entrada|data check-in|data de check-in|arrival date',
  'checkout':'check-out|check out|checkout|saida|data check-out|data de check-out|departure date',
  'checkin_time':'horario de check-in|hora de check-in|check-in time|hora de entrada',
  'checkout_time':'horario de check-out|hora de check-out|check-out time|hora de saida',
  'localizador':'localizador do hotel|localizador|codigo da reserva|confirmation number|booking reference|hotel confirmation|confirmation',
  'contato':'telefone|telefone do hotel|contato|phone','noites':'noites|nights'
 },
 'flight':{
  'trecho':'trecho|direcao|direction','companhia':'companhia|companhia aerea|cia aerea|cia|airline|operado por|carrier',
  'numero':'voo|numero do voo|n voo|flight|flight number','localizador':'localizador|localizador aereo|pnr|codigo da reserva|record locator|booking reference',
  'origem':'origem|aeroporto de origem|de|from|origin','destino':'destino|aeroporto de destino|para|to|destination',
  'saida':'partida|saida|embarque|departure|depart','chegada':'chegada|desembarque|arrival|arrive',
  'saida_data':'data|data do voo|data de saida|data de partida|data de embarque|departure date|flight date',
  'saida_hora':'horario de saida|hora de saida|hora de partida|horario de partida|departure time|dep time',
  'chegada_data':'data de chegada|data de desembarque|arrival date','chegada_hora':'hora de chegada|horario de chegada|arrival time',
  'bagagem':'bagagem|baggage','classe':'classe|class|tarifa','status':'situacao|status'
 },
 'services':{
  'nome':'servico|nome do servico|descricao|produto|atividade|passeio|service|service name|tour|activity|description',
  'categoria':'categoria|tipo|tipo de servico|category|type','data':'data|data de utilizacao|data do passeio|date',
  'horario':'horario|hora|saida|horario de inicio|time|start time','horario_fim':'horario de retorno|hora de termino|end time',
  'localizador':'localizador|codigo|voucher|confirmation|booking reference','fornecedor':'fornecedor|prestador|provider|supplier',
  'ponto_encontro':'ponto de encontro|local de embarque|meeting point|pick up point','contato':'contato|telefone|phone',
  'origem_servico':'origem|from|pickup','destino_servico':'destino|to|drop off','apolice':'apolice|numero da apolice|policy number',
  'plano':'plano|plan','cobertura':'cobertura|coverage','detalhes':'observacoes|instrucoes|notes|instructions'
 }
}
def adaptive_label(kind,label):
 import re
 label=crm_norm(str(label)).strip(' :#.-')
 label=re.sub(r'\s+',' ',label)
 return next((key for key,aliases in ADAPTIVE_ALIASES[kind].items() if label in aliases.split('|')),None)

def adaptive_sections(text):
 """Separate explicit section headings, including bilingual vouchers."""
 import re
 result=[];kind='reserva';current=[]
 for raw in str(text).splitlines():
  line=raw.strip()
  if not line:continue
  normalized=crm_norm(line).strip(' :–-')
  new=None
  if re.fullmatch(r'(?:dados (?:dos?|das?) |lista (?:dos?|das?) |relacao (?:dos?|das?) )?(?:passageiros|viajantes|hospedes|acompanhantes|passengers|guests|guest list|passenger list|travell?ers|rooming list)(?:\s*\(\d+\))?',normalized):new='people'
  elif re.fullmatch(r'(?:hospedagens?|acomodacoes?|hotel(?:s)?|dados da hospedagem|accommodations?|lodging|hotel details)',normalized):new='hotel'
  elif re.fullmatch(r'(?:aereo|aereos|voos?|bilhetes aereos|trechos aereos|itinerario aereo|flight(?:s| details| itinerary)?|air itinerary)',normalized):new='flight'
  elif re.fullmatch(r'(?:servicos(?: contratados| incluidos| adicionais)?|outros servicos|passeios(?: contratados| incluidos)?|traslados|transfers|services|activities|tours|additional services)',normalized):new='services'
  elif re.match(r'^(?:politicas?|termos e condicoes|observacoes gerais|informacoes gerais|terms and conditions|cancellation policy)\b',normalized):new='condicoes'
  elif re.match(r'^(?:hotel|nome do hotel|nome da hospedagem|hotel name|property name)\s*[:|]',normalized):new='hotel'
  elif re.match(r'^(?:voo de (?:ida|volta|retorno)|trecho\s+\d+|flight\s+\d+)\s*[:|]?',normalized):new='flight'
  elif re.match(r'^(?:titular(?: da reserva)?|passageiro\s+\d+|acompanhante\s+\d+|passenger\s+\d+|guest\s+\d+)\s*[:|]',normalized):new='people'
  elif re.match(r'^(?:passeio|traslado|transfer|seguro viagem|travel insurance|tour|excursao|ingresso|aluguel de carro)\s*[:|]',normalized):new='services'
  # Always separate numbered trips/hotels; don't merge their fields.
  boundary=new and (new!=kind or (new in ('hotel','flight','services') and len(current)>1 and ':' in line))
  if boundary:
   if current:result.append((kind,current))
   current=[]
  if new:kind=new
  current.append(line)
 if current:result.append((kind,current))
 return result

def adaptive_table_cells(line):
 import re,csv
 if '|' in line:return [v.strip() for v in line.split('|')]
 if '\t' in line:return [v.strip() for v in line.split('\t')]
 if ';' in line:return next(csv.reader([line],delimiter=';'))
 if ',' in line and '"' in line:
  try:return next(csv.reader([line]))
  except csv.Error:pass
 return [v.strip() for v in re.split(r'\s{2,}',line.strip())]

def adaptive_rows(kind,lines):
 """A header defines an explicit mapping; no shifting when a cell is empty."""
 import re
 rows=[];columns=None;active={}
 def flush():
  nonlocal active
  if active:rows.append(active);active={}
 for line in lines:
  parts=adaptive_table_cells(line)
  mapped=[adaptive_label(kind,x) for x in parts]
  required='Nome' if kind=='people' else 'nome' if kind in ('hotel','services') else 'numero'
  if len(parts)>1 and required in mapped and len([k for k in mapped if k])>=2 and len(set(k for k in mapped if k))==len([k for k in mapped if k]):
   flush();columns=mapped;continue
  if columns:
   if len(parts)==len(columns):
    row={k:v.strip() for k,v in zip(columns,parts) if k and v.strip()}
    if row.get(required):rows.append(row);continue
   columns=None
  # Handle individually labelled consecutive fields in explicit section.
  # Never pair a later passenger identity with the preceding one.
  fragments=re.split(r'\s*\|\s*|\s*;\s*(?=[A-Za-zÀ-ÿ][^:]{0,45}:)',line)
  for frag in fragments:
   match=re.match(r'^\s*([^:]{1,65})\s*:\s*(.+)$',frag)
   if not match:continue
   lab,val=match[1],match[2].strip()
   key=adaptive_label(kind,lab)
   if kind=='people' and re.fullmatch(r'(?:titular(?: da reserva)?|passageiro|acompanhante|passenger|guest)(?:\s+\d+)?',crm_norm(lab)):
    key='Nome'
   if kind=='services' and not key and re.fullmatch(r'passeio|traslado|transfer|seguro viagem|travel insurance|tour|excursao|ingresso|aluguel de carro',crm_norm(lab)):
    key='nome'
   if kind=='flight' and re.fullmatch(r'(?:trecho|flight)\s+\d+|voo de (?:ida|volta|retorno)',crm_norm(lab)):
    key='numero'
   if not key:continue
   if key==required and active.get(required) and active[required]!=val:flush()
   if key in active and active[key]!=val:
    # A contradictory value needs independent review, not an overwrite.
    continue
   active[key]=val
   if kind=='people' and key=='Nome' and crm_norm(lab).startswith('titular'):active['_voucher_role']='Titular'
   if kind=='services' and key=='nome' and lab.lower() not in ('serviço','servico','nome do serviço','description'):active.setdefault('categoria',service_category(lab))
 flush()
 return rows

def adaptive_temporal(row,base):
 raw=row.pop(base,'')
 if raw:
  dates=voucher_date_parts(raw);times=voucher_time_parts(raw)
  if len(set(dates))==1:row.setdefault(base+'_date' if base in ('checkin','checkout') else base+'_data',dates[0])
  if len(set(times))==1:row.setdefault(base+'_time' if base in ('checkin','checkout') else base+'_hora',times[0])

def adaptive_voucher_details(d,pages,known=False):
 import re
 people=[];hotels=[];flights=[];services=[]
 for page in pages:
  for kind,lines in adaptive_sections(page):
   if kind not in ADAPTIVE_ALIASES:continue
   for row in adaptive_rows(kind,lines):
    if kind=='people':
     name=voucher_guest_name(row.get('Nome',''))
     if not name:continue
     person={'Nome':name}
     for key,val in row.items():
      if key!='Nome':
       if key=='_voucher_role':person[key]=val
       else:
        val=passenger_value(key,val)
        if val:person[key]=val
     people.append(person)
    elif kind=='hotel':
     name=voucher_candidate_hotel(row.get('nome'))
     if not name:continue
     row['nome']=name
     for base in ('checkin','checkout'):adaptive_temporal(row,base)
     hotels.append(structured_detail_clean(row,HOTEL_DETAIL_FIELDS))
    elif kind=='flight':
     for base in ('saida','chegada'):adaptive_temporal(row,base)
     f=structured_detail_clean(row,FLIGHT_DETAIL_FIELDS)
     if f.get('numero') and (f.get('saida_data') or f.get('saida_hora') or (f.get('origem') and f.get('destino'))):flights.append(f)
    elif kind=='services':
     if not row.get('nome') or len(row['nome'])>500:continue
     if not row.get('categoria'):row['categoria']=service_category(row['nome'])
     services.append(normalize_service(row))
 if people:
  # Match by name and compatible identity; explicit conflicting documents
  # remain blank and flagged rather than being transferred across passengers.
  selected=[]
  for row in people:
   matches=[p for p in selected if crm_norm(p['Nome'])==crm_norm(row['Nome'])]
   if len(matches)==1:
    p=matches[0]
    for key,val in row.items():
     if key in ('CPF','Nascimento','Passaporte') and p.get(key) and p[key]!=val:
      p.pop(key,None);p['Observações do passageiro']='Dados divergentes no documento. Confira CPF, nascimento e passaporte.'
     elif val and not p.get(key):p[key]=val
   elif not matches:selected.append(dict(row))
  prior=[p for p in d.get('people',[]) if isinstance(p,dict) and p.get('Nome')]
  for p in selected:
   matches=[old for old in prior if crm_norm(old['Nome'])==crm_norm(p['Nome']) and not booking_person_conflict(old,p)]
   if len(matches)==1 and not p.get('Observações do passageiro'):
    for key,val in matches[0].items():
     if val and not p.get(key):p[key]=val
  # An explicitly labelled list can be supplemented by an existing known supplier list.
  # Retain additional names explicitly recognized by the earlier reader,
  # provided they are valid passenger names, not a label or agency contact.
  for old in prior:
   if voucher_guest_name(old['Nome']) and not any(crm_norm(old['Nome'])==crm_norm(p['Nome']) for p in selected):selected.append(old)
  d['people']=selected[:50]
 if hotels:
  existing=d.get('hotel_details',[]) if known else []
  d['hotel_details']=detail_merge(hotels,existing,HOTEL_DETAIL_FIELDS,'hotel')
  h=d['hotel_details'][0]
  for k,v in [('hotel','nome'),('hloc','localizador'),('hotel_address','endereco'),('quarto','quarto'),('regime','regime'),('checkin_date','checkin_date'),('checkout_date','checkout_date'),('checkin_time','checkin_time'),('checkout_time','checkout_time')]:d[k]=h.get(v,'')
  for key in ('checkin','checkout'):d[key]=' '.join(v for v in (d.get(key+'_date'),d.get(key+'_time')) if v)
 if flights:
  existing=d.get('flight_details',[]) if known else []
  d['flight_details']=detail_merge(flights,existing,FLIGHT_DETAIL_FIELDS,'flight')
  d['flights']=[flight_line_from_detail(f) for f in d['flight_details']]
  locs=list(dict.fromkeys(f['localizador'] for f in d['flight_details'] if f.get('localizador')))
  if locs:d['aloc']=' | '.join(locs)
  departures=[f['saida_data'] for f in d['flight_details'] if f.get('saida_data')]
  arrivals=[f['chegada_data'] for f in d['flight_details'] if f.get('chegada_data')]
  if not d.get('ida') and departures:d['ida']=min(departures)
  if not d.get('volta') and len(set(departures))>1:d['volta']=max(arrivals+departures)
 if hotels and not flights:
  starts=[h['checkin_date'] for h in d['hotel_details'] if h.get('checkin_date')]
  ends=[h['checkout_date'] for h in d['hotel_details'] if h.get('checkout_date')]
  if not d.get('ida') and starts:d['ida']=min(starts)
  if not d.get('volta') and ends:d['volta']=max(ends)
 if services:
  # Only explicitly labelled rows; merge equivalent legacy cards instead of duplicating.
  d['services']=merge_services(services,[v for v in d.get('services',[]) if isinstance(v,dict) and not re.match(r'^(?:servi[cç]o|descri[cç][aã]o|produto|categoria|tipo|data|hor[aá]rio|localizador|fornecedor)\s*[:|]',v.get('nome',''),re.I)])
 return normalize_booking_details(d)


def extract_booking(raw, filename='reserva.pdf', allow_ocr=True):
 import re, os
 ext=os.path.splitext(filename.lower())[1]
 if ext=='.pdf':
  pages,native,words=read_native_voucher_pdf(raw,allow_ocr=allow_ocr)
  text='\n'.join(pages)
  detailed=cativa_voucher_detail(pages)
  if detailed is not None:return complete_detailed_voucher(detailed,pages)
  try:parsed=extract_booking_known(raw,pages,words)
  except (ValueError,StopIteration,KeyError,IndexError):parsed=None
  if parsed is not None:
   return complete_detailed_voucher(adaptive_voucher_details(generic_scoped_details(enrich_booking(parsed,text),pages,True),native,True),pages)
  # Prefer spatial lines for tables; native reading order is a fallback for
  # documents whose labels and values are split across columns.
  if not text.strip():text='\n'.join(native)
 elif ext in ('.jpg','.jpeg','.png'):
  if not allow_ocr:raise ValueError('Leitura de imagem requer ação manual.')
  from PIL import Image
  import pytesseract
  text=pytesseract.image_to_string(Image.open(io.BytesIO(raw)),lang='por+eng',timeout=30)
 elif ext=='.docx':
  from docx import Document
  doc=Document(io.BytesIO(raw));text='\n'.join([p.text for p in doc.paragraphs]+[' | '.join(c.text for c in r.cells) for t in doc.tables for r in t.rows])
 elif ext=='.xlsx':
  from openpyxl import load_workbook
  wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True);text='\n'.join(' | '.join(str(c or '') for c in r) for w in wb for r in w.iter_rows(max_row=min(w.max_row or 500,500),max_col=min(w.max_column or 30,30),values_only=True));wb.close()
 elif ext in ('.txt','.csv'):
  try:text=raw.decode('utf-8-sig')
  except UnicodeDecodeError:text=raw.decode('cp1252')
 else:raise ValueError('Formato não suportado.')
 def get(pattern):
  m=re.search(pattern,text,re.I|re.M);return m[1].strip() if m else ''
 def dt(pattern):
  v=get(pattern)
  try:return datetime.strptime(v,'%d/%m/%Y').date().isoformat()
  except ValueError:return ''
 total=get(r'(?:valor total|total com taxas e imp\.|total da reserva)\s*[:|]?\s*(?:R\$\s*)?([\d.]+,\d{2})')
 name=get(r'^cliente\s*[:|]\s*([^\n|]+)')
 name=re.split(r'\s+(?:CPF|RG|Nascimento|Passaporte|Telefone)\s*:',name,maxsplit=1,flags=re.I)[0].strip()
 d=enrich_booking(dict(ref=get(r'(?:reserva|confirmação|localizador|ID)\s*(?:n[º°.]?\s*)?[:#|]\s*([\w-]+)'),total=total.replace('.','').replace(',','.'),ida=dt(r'(?:check-in|embarque|ida)\s*[:|]\s*(\d{2}/\d{2}/\d{4})'),volta=dt(r'(?:check-out|retorno|volta)\s*[:|]\s*(\d{2}/\d{2}/\d{4})'),people=[{'Nome':name,'Nascimento':''}] if name else [],_generic_fallback=True,hotel=get(r'^[ \t]*hotel[ \t]*[:|][ \t]*([^\n|]+)'),hloc='',aloc='',dest=get(r'^destino\s*[:|]\s*([^\n|]+)'),flights=[],services=[],protection='',checkin='',checkout='',operadora='',source_text=text[:40000]),text)
 pages=pages if ext=='.pdf' else [text[:140000]]
 return complete_detailed_voucher(adaptive_voucher_details(generic_scoped_details(d,pages),native if ext=='.pdf' else pages),pages)

def funnel_voucher_context(c,ctx,actor,role):
 """Resolve the server-staged negotiation and customer without guessing another carteira."""
 if role not in ('admin','agent','commercial'):raise ValueError('Acesso não autorizado.')
 i=ctx.get('id');old={};owner=actor
 if i:
  row=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Funil'",(i,)).fetchone()
  if not row or (role=='agent' and row['owner']!=actor):raise ValueError('A negociação não está disponível.')
  old=json.loads(row['data']);owner=row['owner']
  if 'snapshot' in ctx and ctx['snapshot']!=hashlib.sha256(row['data'].encode()).hexdigest():raise ValueError('A negociação mudou após a leitura. Abra a ficha e importe novamente.')
  ctx['snapshot']=hashlib.sha256(row['data'].encode()).hexdigest()
 data=dict(old);data.update(ctx.get('fields',{}))
 wanted=ctx.get('client')
 pinned=crm_record_id(old.get('ID cliente CRM') or old.get('client'))
 if not pinned and i:
  clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,)).fetchall()}
  pinned=linked_client(old,owner,clients)
 if pinned and wanted and pinned!=wanted:raise ValueError('O titular já está vinculado a esta negociação.')
 cid=pinned or wanted;customer=None
 if cid:
  customer=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Clientes'",(cid,)).fetchone()
  if not customer or (role=='agent' and customer['owner']!=actor) or (i and customer['owner']!=owner):raise ValueError('O titular não pertence à carteira desta negociação.')
  owner=customer['owner']
 if role=='commercial' and not customer:raise ValueError('O titular precisa estar cadastrado e selecionado antes de importar o voucher.')
 rid=crm_record_id(old.get('ID reserva CRM'))
 booking=None
 if rid:
  row=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Reservas'",(rid,)).fetchone()
  if not row or row['owner']!=owner or not cid:raise ValueError('A reserva vinculada não está disponível.')
  booking=json.loads(row['data'])
  if crm_record_id(booking.get('ID cliente CRM'))!=cid or crm_record_id(booking.get('ID funil CRM')) not in (None,i):raise ValueError('A reserva pertence a outro titular ou negociação.')
  if cancelled_reservation(booking):raise ValueError('A reserva vinculada está cancelada. Revise sua situação antes de integrar.')
 return old,data,owner,customer,rid,booking

def funnel_preview_page(payload,token,error=None):
 ctx=payload['funnel_context'];i=ctx.get('id')
 cancel=url_for('home',m='Funil',edit=i,closing=1) if i else url_for('home',m='Funil',new=1,closing=1)
 preview=normalize_booking_details(payload['preview'])
 return page(BOOKING_FORM,preview=preview,token=token,error=error,funnel_voucher_review=True,
             review_cancel_url=cancel,selected_titular=payload.get('selected_titular',-1),
             voucher_linked=bool(ctx.get('reservation') or ctx.get('id')))

# The upload request only stores the file. Reading is done in a single
# background worker, and the browser polls a private status page. A voucher
# cannot create a sale until its preview is explicitly confirmed.
_funnel_job_lock=threading.Lock()
_funnel_job_ids=set()
_funnel_job_queue_lock=threading.Lock()

def funnel_job_message(exc):
 message=str(exc)
 if isinstance(exc,ModuleNotFoundError):return 'O leitor de PDF não está instalado. Atualize requirements.txt e publique novamente.'
 if isinstance(exc,ValueError):
  if message.startswith(('A negociação','O titular','A reserva','Acesso não','Limite de 30','PDF sem texto','PDF protegido','Página com texto','Voucher com texto')):return message
 return 'Não foi possível concluir a leitura. Confira se o arquivo abre normalmente e tente novamente. Nenhuma venda foi alterada.'

def funnel_job_read(pending,actor,role):
 try:
  # Multiple browser refreshes cannot start duplicate work.
  with _funnel_job_queue_lock:
   with db() as c:
    row=c.execute("SELECT data FROM records WHERE id=%s AND module='PDF importação temporária' AND owner=%s FOR UPDATE",(pending,actor)).fetchone()
    if not row:return
    payload=json.loads(row['data'])
    if payload.get('voucher_job')!='queued':return
    user=c.execute("SELECT role,permissions FROM users WHERE name=%s",(actor,)).fetchone()
    if not user or user['role']!=role or role not in ('admin','agent','commercial') or not voucher_context_allowed(role,user.get('permissions'),payload.get('funnel_context') or {}):
     payload['voucher_job']='error';payload['job_message']='Acesso alterado. Faça login novamente.';update_record(c,pending,payload);return
    payload['voucher_job']='reading';payload['job_started']=int(time.time());update_record(c,pending,payload)
   try:
    raw=base64.b64decode(payload['content'],validate=True)
    if len(raw)>5*1024*1024:raise ValueError('Arquivo muito grande.')
    d=extract_booking(raw,payload['name'])
    ctx=payload['funnel_context']
    with db() as c:old,data,owner,customer,rid,booking=funnel_voucher_context(c,ctx,actor,role)
    ctx['client']=customer['id'] if customer else None;ctx['reservation']=rid;ctx['owner']=owner
    fallback=booking or data
    for key,label in (('ref','Localizador'),('dest','Destino'),('ida','Ida'),('volta','Volta')):
     if not d.get(key) and fallback.get(label) and not (key in ('ida','volta') and 'Mais de uma data de '+('embarque' if key=='ida' else 'desembarque') in d.get('voucher_date_warning','')):
      d[key]=str(fallback[label])
    amount=parse_sale_amount(fallback.get('Valor'))
    if amount is not None and amount>0:
     d['voucher_total_original']=d.get('total','')
     d['total']=str(amount.quantize(Decimal('.01')))
     d['voucher_price_warning']='O valor da negociação/reserva foi mantido como valor da venda. Confira antes de confirmar.'
     if parse_sale_amount(d['voucher_total_original']) is not None:d['voucher_price_warning']+=' Total identificado no arquivo: '+br_money(parse_sale_amount(d['voucher_total_original']))+'.'
    titles=[p for p in d.get('people',[]) if p.get('_voucher_role')=='Titular'];selected=-1
    if customer:
     person=json.loads(customer['data'])
     matches=[idx for idx,p in enumerate(d.get('people',[])) if crm_norm(person.get('Nome'))==crm_norm(p.get('Nome')) and not booking_person_conflict(person,p)]
     if len(matches)==1 and (not titles or (len(titles)==1 and titles[0]==d['people'][matches[0]])):selected=matches[0]
     else:d['voucher_title_warning']='Confira o titular: esta negociação já está vinculada a '+str(person.get('Nome') or 'um cliente')+'. Se o documento estiver incorreto, cancele e escolha o voucher correspondente.'
    elif len(titles)==1:selected=d['people'].index(titles[0])
    elif not titles and d.get('people') and d['people'][0].get('Nome'):selected=0
    payload.update(preview=d,selected_titular=selected,voucher_job='ready')
   except Exception as exc:
    app.logger.warning('Leitura de voucher: %s',type(exc).__name__)
    payload.update(voucher_job='error',job_message=funnel_job_message(exc))
   with db() as c:
    row=c.execute("SELECT id FROM records WHERE id=%s AND module='PDF importação temporária' AND owner=%s FOR UPDATE",(pending,actor)).fetchone()
    if row:update_record(c,pending,payload)
 except Exception as exc:
  app.logger.warning('Fila de vouchers: %s',type(exc).__name__)
 finally:
  with _funnel_job_lock:_funnel_job_ids.discard(pending)

def schedule_funnel_job(pending,actor,role):
 with _funnel_job_lock:
  if pending in _funnel_job_ids:return
  _funnel_job_ids.add(pending)
 try:threading.Thread(target=funnel_job_read,args=(pending,actor,role),name='voucher-reader',daemon=True).start()
 except Exception:
  with _funnel_job_lock:_funnel_job_ids.discard(pending)
  raise

def funnel_status_page(state,back,message='',refresh=False):
 return render_template_string("""<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Leitura de voucher • Clube Turismo</title><style>*{box-sizing:border-box}body{margin:0;font:16px system-ui;background:#edf4fa;color:#173b5d;min-height:100vh;display:grid;place-items:center}main{background:#fff;border:1px solid #dce7f1;box-shadow:0 12px 40px #173b5d16;border-radius:22px;padding:30px;width:min(90vw,560px)}header{color:#0753a1;font-weight:800;border-bottom:2px solid #ffdc43;padding-bottom:16px}h1{font-size:24px}p{line-height:1.55}.bar{height:9px;background:#e5effa;border-radius:12px;overflow:hidden;margin:24px 0}.bar:before{content:'';display:block;background:#0753a1;height:100%;width:35%;border-radius:12px;animation:progress 1.7s ease-in-out infinite alternate}@keyframes progress{from{transform:translateX(-25%)}to{transform:translateX(210%)}}a{color:#0753a1;text-decoration:none;font-weight:700}small{color:#52708b}</style><main><header>Clube Turismo • CRM</header><h1>{{state}}</h1><p>{{message}}</p>{% if refresh %}<div class="bar" role="progressbar" aria-label="Lendo voucher"></div><p><small>Você pode manter esta tela aberta. Ela será atualizada automaticamente; nenhum cadastro é criado antes da confirmação.</small></p><script>setTimeout(()=>location.reload(),3500)</script>{% endif %}<a href="{{back}}">Voltar ao funil</a></main></html>""",state=state,back=back,message=message,refresh=refresh)

@app.get('/funil/voucher-status')
def funnel_voucher_status():
 from itsdangerous import URLSafeTimedSerializer,BadSignature,SignatureExpired
 if session.get('role') not in ('admin','agent','commercial'):abort(403)
 back=url_for('home',m='Funil')
 try:
  token=request.args.get('token','')[:2000]
  verified=URLSafeTimedSerializer(app.secret_key,salt='booking-preview').loads(token,max_age=1800)
  if verified['user']!=session['user']:abort(403)
  pending=verified['id']
  with db() as c:row=c.execute("SELECT data::jsonb - 'content' AS meta FROM records WHERE id=%s AND module='PDF importação temporária' AND owner=%s",(pending,session['user'])).fetchone()
  if not row:return funnel_status_page('Leitura não disponível',back,'O arquivo expirou ou já foi integrado. Abra a negociação para importar novamente.')
  payload=row['meta'];ctx=payload.get('funnel_context') or {};i=ctx.get('id')
  require_voucher_context(ctx)
  back=url_for('home',m='Funil',edit=i,closing=1) if i else url_for('home',m='Funil',new=1,closing=1)
  state=payload.get('voucher_job')
  if state=='ready' and payload.get('preview'):return funnel_preview_page(payload,token)
  if state=='error':return funnel_status_page('Não foi possível ler o voucher',back,payload.get('job_message') or 'Confira o arquivo e tente novamente.')
  age=int(time.time())-int(payload.get('job_started') or payload.get('job_created') or 0)
  if age>300:return funnel_status_page('Leitura interrompida',back,'O servidor demorou além do limite. Volte e envie o arquivo novamente. Nenhuma venda foi alterada.')
  if state=='queued':schedule_funnel_job(pending,session['user'],session['role'])
  if state in ('queued','reading'):return funnel_status_page('Lendo o voucher…',back,'Estamos extraindo passageiros, hospedagem, voos e serviços contratados.',True)
  return funnel_status_page('Leitura não disponível',back,'Envie o arquivo novamente.')
 except (BadSignature,SignatureExpired,KeyError,ValueError):
  return funnel_status_page('Leitura expirada',back,'Abra a negociação e envie o voucher novamente.')
 except Exception as exc:
  from werkzeug.exceptions import HTTPException
  if isinstance(exc,HTTPException):raise
  app.logger.warning('Status do voucher: %s',type(exc).__name__)
  return funnel_status_page('Leitura temporariamente indisponível',back,'A conexão com o servidor falhou. Aguarde alguns segundos e tente novamente.',True)

@app.route('/funil/ler-voucher',methods=['GET','POST'])
def funnel_voucher():
 from werkzeug.utils import secure_filename
 from itsdangerous import URLSafeTimedSerializer
 if session.get('role') not in ('admin','agent','commercial'):abort(403)
 if request.method=='GET':return redirect(url_for('home',m='Funil'))
 back=url_for('home',m='Funil')
 try:
  i=request.form.get('id',type=int)
  ctx={'id':i,'client':request.form.get('client_ref',type=int),'fields':{k:request.form.get(k,'')[:2000] for k in ('Destino','Valor','Ida','Volta','Localizador','Data da venda','Próximo contato','Observações') if k in request.form}}
  back=url_for('home',m='Funil',edit=i,closing=1) if i else url_for('home',m='Funil',new=1,closing=1)
  f=request.files.get('voucher');filename=secure_filename(f.filename or '') if f else ''
  raw=f.stream.read(5*1024*1024+1) if f else b''
  ext=os.path.splitext(filename.lower())[1]
  if not raw or len(raw)>5*1024*1024 or ext not in BOOKING_READ_EXTENSIONS or (ext=='.pdf' and b'%PDF-' not in raw[:1024]):
   return funnel_status_page('Arquivo inválido',back,'Selecione um voucher válido de até 5 MB, em PDF, imagem, DOCX, XLSX, CSV ou TXT.')
  actor=session['user'];role=session['role']
  with db() as c:
   old,data,owner,customer,rid,booking=funnel_voucher_context(c,ctx,actor,role)
   ctx['client']=customer['id'] if customer else None;ctx['reservation']=rid;ctx['owner']=owner
   payload={'content':base64.b64encode(raw).decode('ascii'),'name':filename,'funnel_context':ctx,'voucher_job':'queued','job_created':int(time.time())}
   # Only discard expired staged uploads; never delete a different, active
   # review in another browser tab.
   c.execute("""DELETE FROM records WHERE module='PDF importação temporária' AND owner=%s AND
    CASE WHEN (data::jsonb->>'job_created') ~ '^[0-9]{1,12}$' THEN (data::jsonb->>'job_created')::bigint < %s ELSE FALSE END""",(actor,int(time.time())-1800))
   pending=insert_record(c,'PDF importação temporária',payload,actor)
  token=URLSafeTimedSerializer(app.secret_key,salt='booking-preview').dumps({'id':pending,'user':actor})
  schedule_funnel_job(pending,actor,role)
  return redirect(url_for('funnel_voucher_status',token=token),code=303)
 except Exception as exc:
  from werkzeug.exceptions import HTTPException
  if isinstance(exc,HTTPException):raise
  app.logger.warning('Envio voucher: %s',type(exc).__name__)
  return funnel_status_page('Não foi possível iniciar a leitura',back,funnel_job_message(exc))


def integrate_funnel_voucher(c,d,payload,actor,role):
 """Close and attach the reviewed voucher atomically; reuse the existing client/reservation."""
 ctx=dict(payload['funnel_context']);old,data,owner,customer,rid,booking=funnel_voucher_context(c,ctx,actor,role)
 if ctx.get('owner')!=owner or ctx.get('reservation')!=rid:raise ValueError('A carteira ou reserva mudou após a leitura. Importe novamente.')
 person=consolidate_passengers(d['people'])[0]
 if customer:
  profile=json.loads(customer['data'])
  if crm_norm(profile.get('Nome'))!=crm_norm(person.get('Nome')) or booking_person_conflict(profile,person):raise ValueError('O titular do voucher não corresponde ao cadastro vinculado.')
  cid=customer['id']
 else:
  matches=customer_candidates(c,person)
  if len(matches)>1:raise ValueError('Há cadastros semelhantes. Selecione o titular existente antes de importar.')
  if matches:
   existing=matches[0];profile=json.loads(existing['data'])
   if existing['owner']!=owner or crm_norm(profile.get('Nome'))!=crm_norm(person.get('Nome')) or booking_person_conflict(profile,person):raise ValueError('O titular já está em outra carteira ou apresenta dados conflitantes. Selecione a ficha correta.')
   cid=existing['id']
  else:
   profile=passenger_profile(person);cid=insert_record(c,'Clientes',profile,owner)
 if booking:
  oldref=str(booking.get('Localizador') or '').strip()
  if oldref and crm_norm(oldref)!=crm_norm(d['ref']):raise ValueError('O localizador é diferente do da reserva vinculada.')
  # The prior sale and its attribution must remain unchanged.
  data.update({k:old.get(k,'') for k in ('Destino','Valor','Ida','Volta','Localizador','Data da venda')})
 else:
  data.update({'Destino':d['dest'],'Valor':d['total'],'Ida':d['ida'],'Volta':d['volta'],'Localizador':d['ref']})
 data.update({'Cliente':profile['Nome'],'ID cliente CRM':str(cid),'Etapa':'Fechamento'})
 i=ctx.get('id')
 if not i:i=insert_record(c,'Funil',data,owner)
 rid=close_funnel(c,i,data,owner,actor,role,legacy_closed=bool(ctx.get('id') and funnel_stage(old.get('Etapa'))=='Fechamento'))
 raw=base64.b64decode(payload['content'],validate=True)
 aid,_=store_integrated_attachment(c,owner,cid,profile['Nome'],raw,payload['name'],rid,None,str(d['ref']),True,strict_scope=True)
 result=integrate_booking(c,d,{'attachment':aid,'client':cid,'owner':owner,'return_reservation':rid,'confirm_sale':True,'preview':d},actor,role)
 return result


@app.route('/importar-reserva-pdf',methods=['GET','POST'])
def booking_pdf():
 from werkzeug.utils import secure_filename
 from itsdangerous import URLSafeTimedSerializer
 signer=URLSafeTimedSerializer(app.secret_key,salt='booking-preview')
 commercial=session.get('role')=='commercial'
 if commercial and (request.method!='POST' or request.form.get('confirm')!='1'):abort(403)
 if request.method=='GET':return page(BOOKING_FORM)
 from decimal import Decimal, InvalidOperation
 if request.form.get('confirm'):
  try:
   verified=signer.loads(request.form.get('token',''),max_age=1800)
   if verified['user']!=session['user']:abort(403)
   with db() as c:
    pending=c.execute("SELECT data FROM records WHERE id=%s AND module='PDF importação temporária' AND owner=%s",(verified['id'],session['user'])).fetchone()
   if not pending:
    if commercial:flash('Importação expirada ou já concluída. Abra a ficha e envie o voucher novamente.','error');return redirect(url_for('home',m='Clientes'))
    return page(BOOKING_FORM,error='Importação expirada ou já concluída. Envie o PDF novamente.')
   payload=json.loads(pending['data']);filename=payload['name']
   if payload.get('funnel_context'):require_voucher_context(payload['funnel_context'])
   elif not payload.get('attachment'):
    require_permission('Arquivos:enviar')
    require_permission('Reservas:criar' if payload.get('return_new_reservation') else 'Importar reserva PDF:ver')
   if request.form.get('register_confirmed_sale')=='1':require_permission('Funil:fechar')
   if commercial and not (commercial_voucher_payload(payload) or commercial_funnel_payload(payload)):abort(403)
   if payload.get('voucher_job') and payload.get('voucher_job')!='ready':return funnel_status_page('Leitura em andamento',url_for('home',m='Funil'),'Aguarde os dados do voucher antes de confirmar.')
   d=normalize_booking_details(payload.get('preview') or extract_booking(base64.b64decode(payload['content']),filename))
   for key in ('ref','dest','hotel','hloc','aloc','ida','volta','total','protection','checkin','checkout','operadora','quarto','regime','hotel_address','cancelamento'):
    d[key]=request.form.get(key,d.get(key,'')).strip()[:500]
   for key in ('checkin','checkout'):
    dt=request.form.get(key+'_date',d.get(key+'_date','')).strip();tm=request.form.get(key+'_time',d.get(key+'_time','')).strip()
    if dt and passenger_date(dt)!=dt:raise ValueError('Confira a data de '+key+'.')
    if tm and voucher_time_parts(tm)!=[tm]:raise ValueError('Confira o horário de '+key+'.')
    d[key+'_date']=dt;d[key+'_time']=tm;d[key]=' '.join(x for x in (dt,tm) if x)
   if d['checkin_date'] and d['checkout_date'] and d['checkin_date']>d['checkout_date']:raise ValueError('Confira as datas de hospedagem.')
   d['people']=booking_passenger_form(request.form,d['people'])
   if request.form.get('structured_voucher')=='1':
    d=detailed_booking_form(request.form,d)
    d['services']=service_confirmation_rows(request.form)
   elif request.form.get('detail_rows')=='1':
    flights=request.form.getlist('flight_row')
    if len(flights)>100:raise ValueError('Muitos trechos aéreos.')
    d['flights']=list(dict.fromkeys(x.strip()[:500] for x in flights if x.strip()))
    d['services']=service_confirmation_rows(request.form)
   else:
    for i in range(len(d['flights'])):d['flights'][i]=request.form.get('flight'+str(i),d['flights'][i])[:500]
    for i,service in enumerate(d['services']):
     service['nome']=request.form.get('service'+str(i),service['nome'])[:500]
     service['data']=service_date(request.form.get('service_date'+str(i),service.get('data','')))
     service['localizador']=request.form.get('service_loc'+str(i),service.get('localizador',''))[:100]
   text_amount=d['total'].replace('R$','').replace(' ','').strip()
   if ',' in text_amount:text_amount=text_amount.replace('.','').replace(',','.')
   if commercial and not payload.get('funnel_context') and not text_amount:d['total']=''
   else:
    amount=Decimal(text_amount)
    if not amount.is_finite() or not 0<amount<100000000:raise ValueError()
    d['total']=str(amount.quantize(Decimal('.01')))
   if (not d['ref'] and not payload.get('return_reservation') and not ((payload.get('funnel_context') or {}).get('reservation') or (payload.get('funnel_context') or {}).get('id'))) or not d['dest'] or date.fromisoformat(d['ida'])>date.fromisoformat(d['volta']):raise ValueError()
  except Exception as exc:
   from werkzeug.exceptions import HTTPException
   if isinstance(exc,HTTPException):raise
   if 'payload' in locals() and payload.get('funnel_context'):
    return funnel_preview_page(payload,request.form.get('token',''),'Confira o titular, o localizador, as datas e o valor da venda. Nenhum registro foi alterado.')
   if 'payload' in locals() and (payload.get('return_reservation') or payload.get('return_new_reservation')):
    message=str(exc) if isinstance(exc,ValueError) and str(exc).startswith(('Confira o campo','Informe o nome','Selecione o titular','Lista de passageiros')) else 'Confira os campos obrigatórios, as datas e o valor total.'
    flash(message+' Nenhum dado da reserva foi alterado.','error')
    return review_return(payload,request.form.get('token',''))
   if commercial and 'payload' in locals() and commercial_voucher_payload(payload):return commercial_review_page(payload,request.form.get('token',''),'Confira o titular, o localizador e as datas. Nenhuma reserva foi alterada.')
   if commercial:flash('Importação expirada ou inválida. Abra a ficha do cliente e envie o voucher novamente.','error');return redirect(url_for('home',m='Clientes'))
   return page(BOOKING_FORM,error='Dados inválidos ou sessão expirada. Envie o PDF novamente.')
 else:
  f=request.files.get('pdf');raw=f.read(5*1024*1024+1) if f else b''
  if request.form.get('from_reservas')=='1' and (not f or not str(f.filename or '').lower().endswith('.pdf') or b'%PDF-' not in raw[:1024]):return booking_upload_error('Selecione um PDF válido de até 5 MB.')
  if not raw or len(raw)>5*1024*1024:return booking_upload_error('Envie arquivo de até 5 MB.')
  try:d=extract_booking(raw,f.filename)
  except ModuleNotFoundError:
   app.logger.error('Importação PDF: dependência ausente')
   return booking_upload_error('Leitor PDF não instalado no servidor. Atualize o requirements.txt e faça novo deploy.')
  except ValueError as exc:
   msg=str(exc)
   if not msg.startswith(('Campo obrigatório não identificado:', 'Modelo não reconhecido.', 'Datas de hospedagem', 'Passageiros não identificados.', 'Trechos aéreos', 'Limite de 30', 'PDF sem texto')):msg='Formato ou datas incompatíveis.'
   if msg.startswith('Campo obrigatório'):msg='Um campo obrigatório da confirmação não foi localizado. Confira se o PDF está completo.'
   return booking_upload_error(msg)
  except Exception as exc:
   app.logger.error('Importação PDF: %s',type(exc).__name__)
   return booking_upload_error('Falha ao processar PDF. Confira se o arquivo abre normalmente e não está protegido por senha.')
  filename=secure_filename(f.filename) or 'reserva.pdf'
  from_new=request.form.get('from_reservas')=='1'
  if from_new and not filename.lower().endswith('.pdf'):return booking_upload_error('Selecione um arquivo PDF.')
  with db() as c:
   c.execute("DELETE FROM records WHERE module='PDF importação temporária' AND owner=%s",(session['user'],))
   pending_id=c.execute('INSERT INTO records(module,data,owner) VALUES(%s,%s,%s) RETURNING id',('PDF importação temporária',json.dumps({'content':base64.b64encode(raw).decode('ascii'),'name':filename,'preview':d,'return_new_reservation':from_new}),session['user'])).fetchone()['id']
  token=signer.dumps({'id':pending_id,'user':session['user']})
  if from_new:return review_return({'return_new_reservation':True},token)
  return page(BOOKING_FORM,preview=d,token=token)
 if request.form.get('confirm'):
  try:
   with db() as c:
    c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
    pending=c.execute("SELECT data FROM records WHERE id=%s AND module='PDF importação temporária' AND owner=%s FOR UPDATE",(verified['id'],session['user'])).fetchone()
    if not pending:raise ValueError('A importação já foi concluída ou expirou.')
    payload=json.loads(pending['data']);payload['confirm_sale']=not commercial and request.form.get('register_confirmed_sale')=='1'
    if commercial and not (commercial_voucher_payload(payload) or commercial_funnel_payload(payload)):raise ValueError('A importação deve estar vinculada a um cliente existente.')
    if payload.get('funnel_context'):require_voucher_context(payload['funnel_context'])
    if payload.get('funnel_context'):cid,rid,aid,updated=integrate_funnel_voucher(c,d,payload,session['user'],session['role'])
    else:cid,rid,aid,updated=integrate_booking(c,d,payload,session['user'],session['role'])
    c.execute("DELETE FROM records WHERE id=%s AND module='PDF importação temporária' AND owner=%s",(verified['id'],session['user']))
  except ValueError as exc:
   if payload.get('funnel_context'):return funnel_preview_page(payload,request.form.get('token',''),str(exc))
   if payload.get('return_reservation') or payload.get('return_new_reservation'):
    flash(str(exc),'error');return review_return(payload,request.form.get('token',''))
   if commercial:return commercial_review_page(payload,request.form.get('token',''),str(exc))
   return page(BOOKING_FORM,error=str(exc),preview=d,token=request.form.get('token',''),attached_client=dict(id=payload['client'],name='Cliente selecionado') if payload.get('client') else None)
  except Exception as exc:
   from werkzeug.exceptions import HTTPException
   if isinstance(exc,HTTPException):raise
   app.logger.error('Integração de reserva: %s',type(exc).__name__)
   if payload.get('funnel_context'):return funnel_preview_page(payload,request.form.get('token',''),'Não foi possível confirmar o fechamento. Nenhum cadastro foi alterado.')
   if payload.get('return_reservation') or payload.get('return_new_reservation'):
    flash('Não foi possível integrar. Nenhuma informação da reserva foi alterada.','error');return review_return(payload,request.form.get('token',''))
   if commercial:return commercial_review_page(payload,request.form.get('token',''),'Não foi possível integrar. Nenhum cadastro relacionado foi alterado; o arquivo anexado permanece salvo.')
   return page(BOOKING_FORM,error='Não foi possível integrar. Nenhum cadastro relacionado foi alterado; o arquivo anexado permanece salvo.')
  if commercial:
   flash('Venda fechada e voucher integrado ao cliente, à reserva e ao pós-venda, com crédito ao vendedor responsável.' if payload.get('funnel_context') else 'Voucher integrado ao cliente, à reserva e ao pós-venda, mantendo o responsável e os valores de venda.')
   return redirect(url_for('home',m='Reservas',record=rid))
  if payload.get('funnel_context'):
   flash('Voucher conferido e integrado ao fechamento, à reserva e ao cadastro do titular.')
   return redirect(url_for('home',m='Reservas',record=rid))
  flash('Reserva integrada. Venda confirmada quando aplicável; valores sincronizados no ranking.' if payload.get('confirm_sale') else 'Reserva atualizada e integrada.' if updated else 'Reserva importada e integrada. O valor financeiro ficou previsto.')
  if payload.get('return_reservation') or payload.get('return_new_reservation'):return redirect(url_for('home',m='Reservas',record=rid))
  return redirect(url_for('home',m='Clientes',client=cid,section='reservas'))

BOOKING_REVIEW_FIELDS='''
<form method="post" action="{{url_for('booking_pdf')}}" class="cg-sectionform" id="booking-review-form">
<input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="confirm" value="1"><input type="hidden" name="token" value="{{token}}"><input type="hidden" name="detail_rows" value="1"><input type="hidden" name="structured_voucher" value="1">
<h3>{{'Confira o voucher do fechamento' if funnel_voucher_review else 'Confira os dados extraídos'}}</h3>{% if funnel_voucher_review %}<p class="cg-note">Nada será cadastrado até confirmar o fechamento. O titular será vinculado à ficha existente ou criado se ainda não existir.</p>{% endif %}{% if preview.get('voucher_price_warning') %}<p class="cg-note">{{preview.voucher_price_warning}}</p>{% endif %}<p class="cg-note">Confira o que foi identificado no PDF. Campos que ficaram em branco podem ser completados manualmente. Em reservas existentes, os serviços anteriormente registrados são preservados.</p>
{% if preview.get('voucher_detail_warning') %}<p class="cg-note">{{preview.voucher_detail_warning}}</p>{% endif %}{% if preview.get('voucher_total_missing') and not preview.get('total') %}<p class="cg-note" role="alert">Este voucher não informa o preço total. {% if session.role=='commercial' %}Deixe em branco se não consta no documento; o valor da venda será mantido.{% else %}Informe o valor da negociação; não use a cobertura do seguro ou proteção como preço.{% endif %}</p>{% endif %}
{% if preview.get('source_pages') %}<details class="cg-subcard"><summary>Conferir documento por página ({{preview.source_pages|length}} páginas)</summary>{% for vpage in preview.source_pages %}<details><summary>Página {{vpage.pagina}}</summary><pre style="white-space:pre-wrap;max-height:420px;overflow:auto">{{vpage.texto}}</pre></details>{% endfor %}</details>{% elif preview.get('source_text') %}<details class="cg-subcard"><summary>Consultar texto extraído do PDF</summary><pre style="white-space:pre-wrap;max-height:420px;overflow:auto">{{preview.source_text}}</pre></details>{% endif %}
<section class="cg-subcard"><h3>Resumo da leitura</h3><div class="cg-grid">{% for title,count in [('Passageiros',preview.people|selectattr('Nome')|list|length),('Trechos aéreos',preview.get('flight_details',[])|length),('Hospedagens',preview.get('hotel_details',[])|length),('Serviços',preview.get('services',[])|length)] %}<article class="cg-subcard"><small>{{title}}</small><h3>{{count}}</h3></article>{% endfor %}</div><p class="cg-note">Revise os campos identificados. Adicione, remova ou complete os cartões conforme o documento. O voucher resumido estará disponível na reserva e no pós-venda após confirmar.</p></section><h4>Datas e dados principais da viagem</h4>{% if preview.get('voucher_date_warning') %}<p class="cg-note" role="status">{{preview.voucher_date_warning}}</p>{% endif %}<div class="cg-formgrid">{% for key,label in [('ref','Localizador da reserva'),('operadora','Operadora'),('dest','Destino'),('ida','Data de embarque / ida'),('volta','Data de desembarque / retorno'),('total','Valor total (R$)')] %}<label>{{label}}<input name="{{key}}" type="{{'date' if key in ('ida','volta') else 'text'}}" value="{{preview.get(key,'')}}" {{'required' if key!='operadora' and not (session.role=='commercial' and key=='total') and (key!='ref' or not ((current is defined and current) or voucher_linked)) else ''}}></label>{% endfor %}</div>
<h4>Hospedagens contratadas</h4>{% if preview.get('voucher_hotel_warning') %}<p class="cg-note" role="status">{{preview.voucher_hotel_warning}}</p>{% endif %}{% if not preview.get('hotel_details') %}<p class="cg-note">Nenhuma hospedagem identificada; adicione apenas se estiver no voucher.</p>{% endif %}
{% macro detail_input(v,prefix,key,label,kind) %}<label {% if kind=='textarea' %}class="cg-formwide"{% endif %}>{{label}}{% if kind=='textarea' %}<textarea name="{{prefix}}_{{key}}" rows="3">{{v.get(key,'')}}</textarea>{% else %}<input name="{{prefix}}_{{key}}" type="{{kind}}" value="{{v.get(key,'')}}">{% endif %}</label>{% endmacro %}
{% macro detailed_card(v,fields,prefix,title) %}<article class="cg-subcard booking-detail-card"><div class="cg-service-heading"><h4>{{title}}</h4><button type="button" class="cg-outline" data-remove-detail>Remover</button></div>{% set essentials=['nome','localizador','endereco','quarto','regime','checkin_date','checkin_time','checkout_date','checkout_time'] if prefix=='hotelcard' else ['trecho','companhia','numero','localizador','origem','destino','saida_data','saida_hora','chegada_data','chegada_hora'] %}<div class="cg-formgrid">{% for key,label,kind in fields if key in essentials or v.get(key) %}{{detail_input(v,prefix,key,label,kind)}}{% endfor %}</div>{% if fields|length > essentials|length %}<details class="cg-subcard"><summary>Mais campos da {{'hospedagem' if prefix=='hotelcard' else 'passagem aérea'}}</summary><div class="cg-formgrid">{% for key,label,kind in fields if key not in essentials and not v.get(key) %}{{detail_input(v,prefix,key,label,kind)}}{% endfor %}</div></details>{% endif %}</article>{% endmacro %}
<div id="booking-hotel-rows">{% for h in preview.get('hotel_details',[]) %}{{detailed_card(h,hotel_detail_fields,'hotelcard',h.get('nome') or 'Hospedagem '+(loop.index|string))}}{% endfor %}</div><template id="booking-hotel-template">{{detailed_card({},hotel_detail_fields,'hotelcard','Nova hospedagem')}}</template><button type="button" class="cg-outline" id="booking-add-hotel">＋ Adicionar hospedagem</button>
<h3>Passageiros desta reserva</h3>{% if not preview.people|selectattr('Nome')|list %}<p class="cg-note" role="alert">Nenhum nome foi localizado nesta leitura. Consulte o texto extraído ou complete os passageiros antes de confirmar.</p>{% endif %}<p class="cg-note">Cada cartão contém somente as informações daquele viajante. Campos não identificados no PDF ficam em branco para conferência. Todos permanecem na mesma reserva.</p>
<input type="hidden" name="passenger_cards" value="1">
{% if preview.get('voucher_title_warning') %}<p class="cg-note" role="alert">{{preview.voucher_title_warning}}</p>{% endif %}<label>Selecione o titular da reserva<select name="titular" required id="booking-titular"><option value="">Escolha o titular</option>{% for p in preview.people %}{% if p.get('Nome') or preview.people|length==1 %}<option value="{{loop.index0}}" {{'selected' if selected_titular is defined and loop.index0==selected_titular else 'selected' if selected_titular is not defined and p.get('_voucher_role')=='Titular' and preview.people|selectattr('_voucher_role','defined')|selectattr('_voucher_role','equalto','Titular')|list|length==1 else ''}}>{{p.get('Nome') or 'Passageiro '+(loop.index|string)}}</option>{% endif %}{% endfor %}</select></label>
{% macro passenger_editor(p,idx) %}<article class="cg-subcard cg-passenger-editor" data-card="{{idx}}"><input type="hidden" name="passenger_id" value="{{idx}}"><div class="cg-passenger-heading"><span class="cg-avatar">✈</span><div><h4 data-passenger-title>{{p.get('Nome') or 'Novo passageiro'}}</h4><small data-passenger-role>Passageiro</small></div><button class="cg-outline" type="button" data-remove-passenger aria-label="Remover este passageiro da leitura">Remover</button></div><div class="cg-formgrid">
{% for fieldindex in [0,1,6,8,9,2,3,4,5,7,10,11] %}{% set key,label,typ=passenger_fields[fieldindex] %}<label>{{label}}<input name="p_{{idx}}_{{fieldindex}}" type="{{typ}}" value="{{p.get(key,'')}}" {% if key=='Nome' %}data-passenger-name required{% endif %}></label>{% endfor %}
</div><details class="cg-subcard" {% if p.get('Bilhete aéreo') or p.get('Assento') or p.get('Serviços individuais') %}open{% endif %}><summary>Informações individuais da viagem</summary><div class="cg-formgrid">{% for key,label,typ in passenger_fields[12:] %}<label>{{label}}{% if typ=='textarea' %}<textarea name="p_{{idx}}_{{loop.index0+12}}" rows="3">{{p.get(key,'')}}</textarea>{% else %}<input name="p_{{idx}}_{{loop.index0+12}}" type="{{typ}}" value="{{p.get(key,'')}}">{% endif %}</label>{% endfor %}</div></details></article>{% endmacro %}
<div id="booking-passenger-rows">{% for p in preview.people %}{% if p.get('Nome') or preview.people|length==1 %}{{passenger_editor(p,loop.index0)}}{% endif %}{% endfor %}</div><template id="booking-passenger-template">{{passenger_editor({},'__IDX__')}}</template><button class="cg-outline" type="button" id="booking-add-passenger">＋ Adicionar acompanhante</button>
<h4>Voos e conexões</h4>{% if not preview.get('flight_details') %}<p class="cg-note">Nenhum voo identificado; adicione apenas se estiver no voucher.</p>{% endif %}<label>Localizador aéreo geral<input name="aloc" value="{{preview.get('aloc','')}}"></label>
<div id="booking-flight-rows">{% for f in preview.get('flight_details',[]) %}{{detailed_card(f,flight_detail_fields,'flightcard',(f.get('trecho') or 'Trecho '+(loop.index|string))+' • '+(f.get('origem') or 'Origem')+' → '+(f.get('destino') or 'Destino'))}}{% endfor %}</div><template id="booking-flight-template">{{detailed_card({},flight_detail_fields,'flightcard','Novo trecho de voo')}}</template><button class="cg-outline" type="button" id="booking-add-flight">＋ Adicionar voo ou conexão</button>
<h4>Passeios e serviços contratados</h4>{% if preview.get('services') %}<p class="cg-note">{{preview.services|length}} serviço(s) identificado(s). Confira cada ficha individual antes de integrar.</p>{% else %}<p class="cg-note">Nenhum passeio ou serviço adicional localizado. Se houver algum no voucher, use Adicionar passeio ou serviço.</p>{% endif %}
{% macro service_row(v) %}<div class="cg-subcard booking-service-edit"><h4>{{v.get('nome') or 'Novo passeio ou serviço'}}</h4><div class="cg-formgrid"><label>Categoria<select name="service_category"><option value="">Identificar pela descrição</option>{% for cat in service_categories %}<option value="{{cat}}" {{'selected' if v.get('categoria')==cat else ''}}>{{cat}}</option>{% endfor %}</select></label><label>Serviço / descrição<input name="service_name" value="{{v.get('nome','')}}" placeholder="Nome do serviço"></label><label>Data de utilização<input type="date" name="service_date" value="{{v.get('data','')}}"></label><label>Localizador<input name="service_locator" value="{{v.get('localizador','')}}"></label>{% set core=['horario','horario_fim','fornecedor','contato','ponto_encontro','origem_servico','destino_servico'] if v.get('categoria') in ['Traslado','Passeio'] else ['horario','fornecedor','contato','apolice','plano','cobertura','vigencia_fim'] if v.get('categoria') in ['Seguro viagem','Proteção de cancelamento'] else ['horario','fornecedor','contato'] %}{% for key,label,kind in service_extra_fields if key in core or v.get(key) %}<label>{{label}}<input name="service_{{key}}" type="{{kind}}" value="{{v.get(key,'')}}"></label>{% endfor %}<details class="cg-formwide"><summary>Campos adicionais do serviço</summary><div class="cg-formgrid">{% for key,label,kind in service_extra_fields if key not in core and not v.get(key) %}<label>{{label}}<input name="service_{{key}}" type="{{kind}}" value="{{v.get(key,'')}}"></label>{% endfor %}</div></details><label class="cg-formwide">Observações e instruções adicionais<textarea rows="3" name="service_details">{{v.get('detalhes','')}}</textarea></label></div><button class="cg-outline" type="button" data-remove-service>Remover linha</button></div>{% endmacro %}
<div id="booking-service-rows">{% for v in preview.get('services',[]) %}{{service_row(v)}}{% endfor %}</div>
<template id="booking-service-template">{{service_row({})}}</template><button type="button" class="cg-outline" id="booking-add-service">＋ Adicionar passeio ou serviço</button>
<h4>Seguro, proteção e condições</h4><p class="cg-note">Cada apólice ou proteção contratada aparece também nos cartões de serviços. Cobertura não é valor da venda.</p><div class="cg-formgrid"><label>Seguro / proteção<input name="protection" value="{{preview.get('protection','')}}"></label><label>Política de cancelamento<input name="cancelamento" value="{{preview.get('cancelamento','')}}"></label></div>
<label class="cg-formwide">Informações adicionais e assistência<textarea rows="5" name="voucher_notes">{{preview.get('voucher_notes','')}}</textarea></label><p class="cg-note">{% if session.role=='commercial' %}O responsável, a situação da venda e os valores existentes serão mantidos. Nenhum lançamento financeiro será alterado.{% else %}As vendas concluídas e os pagamentos existentes não serão substituídos. Uma nova previsão financeira só é criada quando necessária.{% endif %}</p>{% if funnel_voucher_review %}<p><b>Ao confirmar, a negociação será fechada e a reserva, o voucher e os passageiros serão vinculados.</b></p>{% elif session.role!='commercial' %}<label style="display:flex;gap:10px;align-items:center"><input type="checkbox" name="register_confirmed_sale" value="1" style="width:auto;margin:0">Esta reserva é uma venda fechada — incluir no ranking e no Dashboard</label>{% endif %}
<div class="cg-form-actions"><a class="cg-outline" href="{{review_cancel_url if review_cancel_url is defined else url_for('booking_pdf')}}">Cancelar</a><button class="cg-primary">{{"Confirmar fechamento e integrar voucher" if funnel_voucher_review else "Confirmar e integrar dados"}}</button></div></form>
<script>(()=>{const form=document.getElementById('booking-review-form');if(!form)return;const sel=document.getElementById('booking-titular'),passengers=document.getElementById('booking-passenger-rows'),passengerTemplate=document.getElementById('booking-passenger-template');let nextId=Math.max(-1,...Array.from(passengers.children,x=>Number(x.dataset.card)))+1;
function syncPassengers(){const old=sel.value;while(sel.options.length>1)sel.remove(1);Array.from(passengers.children).forEach((card,i)=>{const id=card.dataset.card,n=card.querySelector('[data-passenger-name]').value.trim();const option=document.createElement('option');option.value=id;option.textContent=n||'Passageiro '+(i+1);sel.append(option);card.querySelector('[data-passenger-title]').textContent=n||'Passageiro '+(i+1);card.querySelector('[data-passenger-role]').textContent=id===old?'Titular da reserva':'Acompanhante';});if(Array.from(sel.options).some(o=>o.value===old))sel.value=old;else sel.value='';}
passengers.addEventListener('input',e=>{if(e.target.matches('[data-passenger-name]'))syncPassengers();});sel.addEventListener('change',syncPassengers);
passengers.addEventListener('click',e=>{if(e.target.matches('[data-remove-passenger]')){if(passengers.children.length<=1)return;const card=e.target.closest('[data-card]');if(!window.confirm('Remover este passageiro da leitura atual? Os cadastros e reservas anteriores não serão apagados.'))return;card.remove();syncPassengers();}});
document.getElementById('booking-add-passenger').addEventListener('click',()=>{if(passengers.children.length>=50||nextId>999)return;const id=String(nextId++),fragment=passengerTemplate.content.cloneNode(true),card=fragment.querySelector('[data-card]');card.dataset.card=id;fragment.querySelectorAll('[name]').forEach(el=>{el.name=el.name.replace('__IDX__',id);if(el.name==='passenger_id')el.value=id;});passengers.append(fragment);syncPassengers();card.querySelector('[data-passenger-name]').focus();});syncPassengers();
const rows=document.getElementById('booking-service-rows'),template=document.getElementById('booking-service-template');document.getElementById('booking-add-service').addEventListener('click',()=>{if(rows.children.length<100)rows.append(template.content.cloneNode(true));});rows.addEventListener('click',e=>{if(e.target.matches('[data-remove-service]'))e.target.closest('.booking-service-edit').remove();});
for(const kind of ['hotel','flight']){const container=document.getElementById('booking-'+kind+'-rows'),tpl=document.getElementById('booking-'+kind+'-template'),btn=document.getElementById('booking-add-'+kind);if(!container||!tpl||!btn)continue;btn.addEventListener('click',()=>{if(container.children.length<100){container.append(tpl.content.cloneNode(true));container.lastElementChild.querySelector('input')?.focus();}});container.addEventListener('click',e=>{if(e.target.matches('[data-remove-detail]'))e.target.closest('.booking-detail-card')?.remove();});}})();</script>
'''
BOOKING_FORM='''<section class="cg-heading"><div><h2>{{"Fechamento • leitura do voucher" if funnel_voucher_review else "Importação inteligente de reservas"}}</h2><p>Importe a confirmação e confira todos os serviços antes de salvar.</p></div></section>{% if error %}<article role="alert">{{error}}</article>{% endif %}{% if success %}<article role="status">{{success}}</article>{% endif %}{% if preview %}{% if attached_client %}<p class="cg-note">Arquivo já salvo no cadastro de {{attached_client.name}}.</p>{% endif %}'''+BOOKING_REVIEW_FIELDS+'''{% else %}<form method="post" enctype="multipart/form-data" action="/importar-reserva-pdf"><input type="hidden" name="csrf" value="{{session.csrf}}"><label>Arquivo da reserva</label><input type="file" name="pdf" accept=".pdf,.jpg,.jpeg,.png,.docx,.xlsx,.csv,.txt" required><button class="cg-primary">Ler arquivo</button></form>{% endif %}'''

def review_return(payload,token):
 rid=payload.get('return_reservation')
 return redirect(url_for('home',m='Reservas',record=rid,review=token) if rid else url_for('home',m='Reservas',new=1,review=token))

def booking_upload_error(message):
 if request.form.get('from_reservas')=='1':
  flash(message,'error')
  return redirect(url_for('home',m='Reservas',new=1))
 return page(BOOKING_FORM,error=message)

def load_reservation_review(token,rid,creating):
 from itsdangerous import URLSafeTimedSerializer
 if not token:return None
 try:
  verified=URLSafeTimedSerializer(app.secret_key,salt='booking-preview').loads(token,max_age=1800)
  if verified['user']!=session['user']:return None
  with db() as c:
   row=c.execute("SELECT data FROM records WHERE id=%s AND module='PDF importação temporária' AND owner=%s",(verified['id'],session['user'])).fetchone()
  if not row:return None
  p=json.loads(row['data'])
  if rid and p.get('return_reservation')==rid:return p['preview']
  if creating and p.get('return_new_reservation') and not p.get('return_reservation'):return p['preview']
 except Exception:pass
 return None


# Administração de equipe, carteiras e ranking de vendas.
ROLE_LABELS={'admin':'Administrador','agent':'Vendedor','commercial':'Comercial operacional'}
TRANSFER_MODULES=('Clientes','Reservas','Pós-venda','Documentos','Financeiro','Funil','Cotações','PDF pós-venda')
SALE_STATES={'fechado','fechada','confirmado','confirmada','vendido','vendida','concluido','concluida','pago','paga','emitido','emitida','finalizado','finalizada','venda confirmada'}

def crm_norm(value):
 return ''.join(ch for ch in unicodedata.normalize('NFKD',str(value or '').strip().casefold()) if not unicodedata.combining(ch))

def confirmed_sale(data):
 return crm_norm(data.get('Situação')) in SALE_STATES

def sale_credit(row):
 return str(row['data'].get('Vendedor da venda') or '').strip() or str(row.get('owner') or '').strip()

def parse_sale_amount(value):
 from decimal import InvalidOperation
 if value is None or not str(value).strip():return None
 try:
  import re
  original=str(value).strip()
  currency=bool(re.match(r'^(?:R\$|BRL)\s*',original,re.I))
  text=re.sub(r'^(?:R\$|BRL)\s*','',original,flags=re.I).replace(' ','').replace('\xa0','').strip()
  if ',' in text:text=text.replace('.','').replace(',','.')
  elif (currency or text.count('.')>1) and re.fullmatch(r'\d{1,3}(?:\.\d{3})+',text):text=text.replace('.','')
  amount=Decimal(text)
  return amount if amount.is_finite() and 0<=amount<=Decimal('1000000000000') else None
 except (InvalidOperation,ValueError):return None

def sale_value(value):
 amount=parse_sale_amount(value)
 return amount if amount is not None else Decimal(0)

def stored_sale_amount(data):
 # The actual saved sale amount is authoritative; only missing/invalid
 # values may be recovered from the stored confirmation.
 amount=parse_sale_amount(data.get('Valor'))
 if amount is not None:return amount
 detail=data.get('Detalhes da reserva')
 for candidate in (data.get('Valor da confirmação'),detail.get('total') if isinstance(detail,dict) else None):
  recovered=parse_sale_amount(candidate)
  if recovered is not None:return recovered
 return None

def cancelled_reservation(data):
 state=crm_norm(data.get('Situação'))
 return any(word in state for word in ('cancelad','estornad','reembolsad','desistenc','anulad','recusad','perdid'))

# Approved one-time regularization of the reservations already present at deployment.
# Future imports are not affected by this marker, and no financial settlement is recorded.
HISTORIC_SALES_MIGRATION='reservas_existentes_confirmadas_2026_12_16_v1'
HISTORIC_FERNANDA_FALLBACK=True

def reconcile_existing_sales(c,fallback_fernanda=False):
 agents={r['name'] for r in c.execute("SELECT name FROM users WHERE role='agent'")}
 fernandas=[name for name in agents if crm_norm(name).startswith('fernanda')]
 fallback=fernandas[0] if fallback_fernanda and len(fernandas)==1 else None
 summary={'reservas':0,'confirmadas':0,'creditos':0,'valores_recuperados':0,'canceladas_preservadas':0,'sem_valor':0,'sem_vendedor':0}
 for r in c.execute("SELECT id,owner,data FROM records WHERE module='Reservas' ORDER BY id FOR UPDATE"):
  summary['reservas']+=1
  old=json.loads(r['data']);d=dict(old)
  if cancelled_reservation(d):
   summary['canceladas_preservadas']+=1;continue
  if not confirmed_sale(d):
   d['Situação anterior à regularização']=d.get('Situação','')
   d['Situação']='Confirmada';summary['confirmadas']+=1
   d['Venda histórica regularizada em']=datetime.now(ZoneInfo('America/Sao_Paulo')).isoformat()
  credit=sale_credit(r|{'data':d})
  if credit not in agents and fallback:
   d['Vendedor anterior à regularização']=d.get('Vendedor da venda') or r['owner'] or ''
   d['Vendedor da venda']=fallback
  elif not str(d.get('Vendedor da venda') or '').strip() and r['owner'] in agents:
   d['Vendedor da venda']=r['owner']
  if d.get('Vendedor da venda')!=old.get('Vendedor da venda'):summary['creditos']+=1
  if sale_credit(r|{'data':d}) not in agents:summary['sem_vendedor']+=1
  value=stored_sale_amount(d)
  if parse_sale_amount(d.get('Valor')) is None and value is not None:
   d['Valor anterior à regularização']=d.get('Valor','')
   d['Valor']=str(value);summary['valores_recuperados']+=1
  if value is None or value<=0:summary['sem_valor']+=1
  if d!=old:update_record(c,r['id'],d)
 return summary

def run_existing_sales_migration():
 try:
  with db() as c:
   c.execute("CREATE TABLE IF NOT EXISTS crm_migrations (key TEXT PRIMARY KEY, applied_at TIMESTAMPTZ DEFAULT now(), summary TEXT NOT NULL)")
   c.execute("LOCK TABLE crm_migrations IN SHARE ROW EXCLUSIVE MODE")
   if c.execute("SELECT key FROM crm_migrations WHERE key=%s",(HISTORIC_SALES_MIGRATION,)).fetchone():return
   c.execute("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
   c.execute("LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE")
   summary=reconcile_existing_sales(c,HISTORIC_FERNANDA_FALLBACK)
   c.execute("INSERT INTO crm_migrations(key,summary) VALUES(%s,%s)",(HISTORIC_SALES_MIGRATION,json.dumps(summary,ensure_ascii=False)))
  app.logger.info('Regularização das vendas existentes: %s',summary)
 except Exception as exc:
  # Roll back the entire migration instead of blocking startup on a legacy record.
  app.logger.error('Regularização de vendas não concluída: %s',type(exc).__name__)

def sale_date(data):
 for k in ('Data da venda','Data de venda','Data Venda','Data venda'):
  raw=str(data.get(k) or '').strip()[:10]
  for fmt in ('%Y-%m-%d','%d/%m/%Y'):
   try:return datetime.strptime(raw,fmt).date()
   except ValueError:pass
 return None

def sale_period(data):
 value=sale_date(data)
 return value.strftime('%Y-%m') if value else ''

def read_sales_filter(args):
 import calendar,re
 # Preserve compatibility with bookmarks that used the old month filter.
 period=str(args.get('period',''))[:20]
 mode=str(args.get('filter_mode','') or ('month' if period else 'all'))
 if mode not in ('all','day','month','range'):mode='all'
 day=str(args.get('sale_day',''))[:20] if mode=='day' else ''
 period=period if mode=='month' else ''
 start=str(args.get('range_start',''))[:20] if mode=='range' else ''
 end=str(args.get('range_end',''))[:20] if mode=='range' else ''
 first=last=None;error='';label='Todos os períodos'
 def exact_iso(raw):
  if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw):raise ValueError('date')
  return date.fromisoformat(raw)
 try:
  if mode=='day':
   first=last=exact_iso(day)
   label='Dia '+first.strftime('%d/%m/%Y')
  elif mode=='month':
   if not re.fullmatch(r'\d{4}-\d{2}',period):raise ValueError('month')
   first=datetime.strptime(period,'%Y-%m').date()
   last=date(first.year,first.month,calendar.monthrange(first.year,first.month)[1])
   label='Mês '+first.strftime('%m/%Y')
  elif mode=='range':
   first=exact_iso(start);last=exact_iso(end)
   if first>last:raise ValueError('range')
   label=first.strftime('%d/%m/%Y')+' a '+last.strftime('%d/%m/%Y')
 except (ValueError,OverflowError):
  error='Selecione uma data válida para filtrar.' if mode in ('day','month') else 'Selecione a data inicial e final; a data inicial não pode ser posterior à final.'
  label='Período inválido';first=last=None
 return dict(filter_mode=mode,sale_day=day,period=period,range_start=start,range_end=end,filter_start=first,filter_end=last,filter_label=label,filter_error=error)

def sale_matches_filter(data,filters):
 if filters.get('filter_error'):return False
 if filters['filter_mode']=='all':return True
 value=sale_date(data)
 return bool(value and filters['filter_start']<=value<=filters['filter_end'])

def br_money(value):
 return 'R$ '+format(value,',.2f').translate(str.maketrans(',.','.,'))

def ranking_stats(sales, agents, period=''):
 stats={name:dict(name=name,quantity=0,value=Decimal(0)) for name in agents}
 outside=0;outside_value=Decimal(0)
 for r in sales:
  d=r['data']
  if not confirmed_sale(d) or (period and sale_period(d)!=period):continue
  seller=sale_credit(r);amount=stored_sale_amount(d) or Decimal(0)
  if seller not in stats:
   outside+=1;outside_value+=amount;continue
  stats[seller]['quantity']+=1;stats[seller]['value']+=amount
 ordered=sorted(stats.values(),key=lambda r:(-r['value'],-r['quantity'],crm_norm(r['name'])))
 peak=max((r['value'] for r in ordered),default=Decimal(0))
 total=sum((r['value'] for r in ordered),Decimal(0))
 count=sum(r['quantity'] for r in ordered)
 for i,r in enumerate(ordered):
  r['rank']=i+1
  if i and (r['value'],r['quantity'])==(ordered[i-1]['value'],ordered[i-1]['quantity']):r['rank']=ordered[i-1]['rank']
  r['width']=float(r['value']/peak*100) if peak else 0
  r['total_text']=br_money(r['value'])
  r['ticket']=br_money(r['value']/r['quantity'] if r['quantity'] else Decimal(0))
 agency_total=total+outside_value;agency_quantity=count+outside
 return dict(ranking=ordered,total=br_money(total),quantity=count,ticket=br_money(total/count if count else Decimal(0)),outside=outside,outside_value=br_money(outside_value),agency_total=br_money(agency_total),agency_quantity=agency_quantity,agency_ticket=br_money(agency_total/agency_quantity if agency_quantity else Decimal(0)))

RANKING_INDICATORS='''<p class="sales-filter-label">Período: {{filter_label}}</p>{% if filter_error %}<article role="alert">{{filter_error}}</article>{% endif %}<div class="cg-subcard"><strong>{{reservations_count}} reserva(s) cadastrada(s) no filtro</strong> · {{agency_quantity}} venda(s) confirmada(s) · {{pending_count}} a conferir · {{cancelled_count}} cancelada(s).{% if missing_amount %}<p>{{missing_amount}} venda(s) sem valor positivo cadastrado. Confira o campo Valor na reserva.</p>{% endif %}{% if undated_total %}<p>{{undated_total}} venda(s) sem data de fechamento registrada; aparecem somente em Todos os períodos. Preencha a Data da venda na reserva para filtrá-las no calendário.</p>{% endif %}{% if pending_count and session.role in ('admin','agent') %}<p><a class="cg-outline" href="{{url_for('home',m='Reservas')}}">Conferir reservas</a></p>{% endif %}</div><div class="grid"><article><small>Valor das vendas confirmadas</small><h2>{{agency_total}}</h2></article><article><small>Total vendido pela equipe</small><h2>{{total}}</h2></article><article><small>Vendas confirmadas</small><h2>{{agency_quantity}}</h2></article><article><small>Ticket médio geral</small><h2>{{agency_ticket}}</h2></article></div>
<article><div class="rankrow"><strong>Posição</strong><strong>Vendedor</strong><strong>Vendas</strong><strong class="ranktotal">Valor vendido</strong><strong class="rankticket">Ticket médio</strong></div>
{% for r in ranking %}<div class="rankrow"><div class="rankpos">{% if r.rank==1 and r.quantity %}🏆{% else %}{{r.rank}}º{% endif %}</div><div><b>{{r.name}}</b>{% if r.name==session.user %} <small>(você)</small>{% endif %}<div class="ranktrack"><div class="rankbar" style="width:{{r.width}}%"></div></div></div><div>{{r.quantity}}</div><strong class="ranktotal">{{r.total_text}}</strong><div class="rankticket">{{r.ticket}}</div></div>{% else %}<p>Nenhum vendedor cadastrado.</p>{% endfor %}</article>
{% if outside %}<article><b>{{outside}} venda(s) de {{outside_value}} fora do ranking.</b><p>São reservas de administradores, perfis comerciais ou responsáveis que não estão cadastrados como vendedores. {% if session.role=='admin' %}Revise o vendedor da venda na aba Reservas.{% endif %}</p></article>{% endif %}
'''
RANKING_PAGE='''<style>.rankrow{display:grid;grid-template-columns:76px minmax(130px,1.5fr) minmax(85px,.7fr) minmax(140px,1fr) minmax(120px,1fr);gap:12px;align-items:center;padding:16px 8px;border-bottom:1px solid #e0e8f2}.rankpos{font-size:24px;font-weight:800;color:#0753a1}.ranktrack{height:8px;background:#e8eff7;border-radius:10px;overflow:hidden;margin-top:8px}.rankbar{height:100%;background:#2184cd;border-radius:10px}.rankrow:first-of-type .rankbar{background:#ffcd27}@media(max-width:700px){.rankrow{grid-template-columns:50px 1fr 100px}.rankrow .rankticket{display:none}.rankrow .ranktotal{grid-column:2/-1}}</style>
<section class="modulehero"><div><h2>🏆 Ranking de vendas</h2><p>Desempenho da equipe de vendedores por valor vendido.</p></div></section>
<form method="get" class="searchbar sales-date-filter"><input type="hidden" name="m" value="Ranking de vendas">'''+SALES_CALENDAR_FIELDS+'''<button>Filtrar</button><a class="cg-outline" href="{{url_for('home',m='Ranking de vendas')}}">Limpar</a></form>
<section id="live-sales" data-refresh="{{url_for('sales_refresh',view='ranking',filter_mode=filter_mode,sale_day=sale_day,period=period,range_start=range_start,range_end=range_end)}}">'''+RANKING_INDICATORS+'''</section>
<p class="cg-note" id="sales-refresh-status">Ranking atualizado automaticamente a cada 60 segundos.</p>
<article><small>Conta somente reservas em situação de venda confirmada, fechada, concluída, paga, emitida ou finalizada. Não soma cotações, previsões ou registros financeiros. Valores são o total da reserva, não lucro ou comissão. O ranking mantém o crédito da venda mesmo quando a carteira muda de vendedor.</small></article>'''+SALES_CALENDAR_STYLE+SALES_CALENDAR_SCRIPT+SALES_AUTO_REFRESH

def sales_report(view):
 from collections import defaultdict
 role=session.get('role');actor=session.get('user')
 if role not in ('admin','agent','commercial') or view not in ('dashboard','ranking') or (role=='commercial' and view!='ranking'):abort(403)
 with db() as c:
  agents=[r['name'] for r in c.execute("SELECT name FROM users WHERE role='agent' ORDER BY name")]
  if view=='dashboard' and role=='agent':
   rows=c.execute("SELECT owner,data FROM records WHERE module='Reservas' AND COALESCE(NULLIF(BTRIM(data::jsonb->>'Vendedor da venda'),''),BTRIM(owner))=%s",(actor,)).fetchall()
  else:rows=c.execute("SELECT owner,data FROM records WHERE module='Reservas'").fetchall()
 raw_sales=[dict(owner=r['owner'],data=json.loads(r['data'])) for r in rows]
 raw_sales=[r for r in raw_sales if view!='dashboard' or role!='agent' or sale_credit(r)==actor]
 sales=[r for r in raw_sales if confirmed_sale(r['data']) and not cancelled_reservation(r['data'])]
 owners=sorted(({sale_credit(r) for r in sales if sale_credit(r)}|set(agents)) if role=='admin' else {actor},key=crm_norm)
 owner=request.args.get('owner','')[:100] if view=='dashboard' else ''
 if role=='admin' and owner and owner not in owners:owners=sorted(owners+[owner[:100]],key=crm_norm);owner=owner[:100]
 elif owner not in owners:owner=''
 if owner:sales=[r for r in sales if sale_credit(r)==owner]
 filters=read_sales_filter(request.args)
 selected=[r for r in sales if sale_matches_filter(r['data'],filters)]
 ranked_agents=[a for a in agents if (not owner or a==owner) and (view!='dashboard' or role!='agent' or a==actor)]
 report=ranking_stats(selected,ranked_agents)
 relevant=[r for r in raw_sales if (not owner or sale_credit(r)==owner) and sale_matches_filter(r['data'],filters)]
 report.update(reservations_count=len(relevant),pending_count=sum(not confirmed_sale(r['data']) and not cancelled_reservation(r['data']) for r in relevant),cancelled_count=sum(cancelled_reservation(r['data']) for r in relevant),missing_amount=sum(not stored_sale_amount(r['data']) for r in selected),undated_count=sum(not sale_date(r['data']) for r in selected),undated_total=sum(not sale_date(r['data']) for r in sales))
 destinations=defaultdict(Decimal);months=defaultdict(Decimal)
 daily=bool(filters['filter_start'] and filters['filter_end'] and (filters['filter_end']-filters['filter_start']).days<=31)
 for r in selected:
  d=r['data'];v=stored_sale_amount(d) or Decimal(0);destinations[str(d.get('Destino') or 'Não informado')]+=v
  day=sale_date(d)
  months[(day.isoformat() if daily else sale_period(d)) or 'Sem data']+=v
 def bars(items):
  peak=max((v for _,v in items),default=0)
  return [(k,br_money(v),float(v/peak*100) if peak else 0) for k,v in items]
 report.update(owners=owners,owner=owner,**filters,charts=[('Vendas por dia de fechamento' if daily else 'Vendas por mês de fechamento',bars([(date.fromisoformat(k).strftime('%d/%m/%Y') if daily and k!='Sem data' else k,v) for k,v in sorted(months.items())])),('Destinos mais vendidos',bars(sorted(destinations.items(),key=lambda x:-x[1])[:10])),('Ranking de vendas por vendedor',[(r['name'],r['total_text'],r['width']) for r in report['ranking']])])
 return report

def ranking_page():
 return page(RANKING_PAGE,**sales_report('ranking'))

@app.get('/indicadores-vendas')
def sales_refresh():
 view=request.args.get('view','')
 report=sales_report(view)
 response=Response(render_template_string(DASHBOARD_SALES if view=='dashboard' else RANKING_INDICATORS,**report),mimetype='text/html')
 response.headers['X-CRM-Sales-Fragment']='1'
 response.headers['Cache-Control']='no-store, private'
 return response

# Galeria de clientes: cartões compactos e ficha individual em janela modal.
CLIENTS_PER_PAGE=24
CLIENT_PUBLIC_FIELDS=('WhatsApp','E-mail','CPF','Passaporte','Validade do passaporte','Nascimento','Cidade','Destino','Observações','Preferências','Autorização ofertas WhatsApp')
CLIENT_CARD_CSS='''
<style>
.client-gallery{--cg-blue:#0753a1;--cg-ink:#16314d;--cg-muted:#5c6d81;--cg-line:#e2eaf2;--cg-yellow:#ffcf32}
.cg-heading{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:24px 26px;border-radius:22px;background:linear-gradient(110deg,#073f82,#0865bd);color:#fff;margin-bottom:18px}
.cg-heading h2{margin:0 0 5px;color:white;font-size:clamp(25px,3vw,36px);letter-spacing:-.7px}.cg-heading p{margin:0;color:#e1efff}
.cg-heading-actions{display:flex;gap:10px;flex-wrap:wrap;justify-content:flex-end}.cg-primary,.cg-heading-actions .cg-primary{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:12px 17px;border-radius:12px;background:#0753a1;color:white;text-decoration:none;font-weight:750;white-space:nowrap;border:0;cursor:pointer}.cg-heading-actions .cg-primary{background:#ffda43;color:#16314d}.cg-outline{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:11px 14px;border:1px solid #d5e3f1;border-radius:11px;background:white;color:#0753a1;text-decoration:none;font-weight:700;white-space:nowrap}.cg-heading-actions .cg-outline{background:#ffffff17;color:#fff;border-color:#ffffff57}
.cg-toolbar{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;margin:0 0 20px}.cg-search{display:flex;align-items:center;gap:9px;background:#fff;border:1px solid var(--cg-line);border-radius:13px;padding:8px 10px;box-shadow:0 3px 12px #16314d08;max-width:700px;flex:1;min-width:240px;margin:0}.cg-search input{border:0;background:transparent;margin:0;min-width:0;flex:1;box-shadow:none;padding:10px}.cg-search button{padding:10px 16px;border-radius:9px;white-space:nowrap}.cg-count{color:var(--cg-muted);font-weight:650}.cg-count strong{color:var(--cg-blue);font-size:19px}
.cg-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,242px),1fr));gap:16px}.cg-card{position:relative;display:flex;flex-direction:column;gap:14px;min-width:0;text-decoration:none;color:var(--cg-ink);padding:19px 18px 16px;background:#fff;border:1px solid var(--cg-line);border-radius:19px;box-shadow:0 5px 19px #18334f08;transition:transform .15s,border-color .15s,box-shadow .15s;overflow:hidden}.cg-card:hover{transform:translateY(-3px);border-color:#9abde2;box-shadow:0 9px 22px #173f7420}.cg-card:focus-visible,.cg-primary:focus-visible,.cg-outline:focus-visible,.cg-tab:focus-visible{outline:3px solid #eabf20;outline-offset:3px}.cg-card-top{display:flex;align-items:center;gap:12px;min-width:0}.cg-avatar{height:49px;width:49px;flex:none;border-radius:16px;display:grid;place-items:center;background:#e8f1ff;color:#0753a1;font-size:19px;font-weight:850;letter-spacing:.5px}.cg-card:nth-child(4n+2) .cg-avatar{background:#fff3ce;color:#885a07}.cg-card:nth-child(4n+3) .cg-avatar{background:#e8f5ef;color:#23694c}.cg-card:nth-child(4n+4) .cg-avatar{background:#f0ecff;color:#65509d}.cg-name{min-width:0;flex:1}.cg-name h3{margin:0 0 3px;font-size:16px;line-height:1.25;overflow-wrap:anywhere;color:var(--cg-ink)}.cg-name small{font-size:12px;color:var(--cg-muted);overflow-wrap:anywhere}.cg-contact{display:grid;gap:7px;min-width:0;font-size:13px;color:#425a72;margin-bottom:2px}.cg-contact div{display:flex;gap:8px;align-items:baseline;min-width:0}.cg-contact b{flex:none;width:72px;color:#67788c;font-size:11px;font-weight:650}.cg-contact span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.cg-card-foot{margin-top:auto;padding-top:12px;border-top:1px solid #edf1f6;display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12px}.cg-family{color:#5b6e85}.cg-open{color:#0753a1;font-weight:800;white-space:nowrap}.cg-empty{grid-column:1/-1;text-align:center;padding:40px 16px;border:1px dashed #c2d3e5;background:#fff;border-radius:18px}.cg-pager{display:flex;align-items:center;justify-content:center;gap:13px;margin:24px 0 8px;flex-wrap:wrap}
.cg-dialog{padding:0;border:none;border-radius:23px;background:#fff;color:var(--cg-ink);width:min(900px,calc(100vw - 30px));max-width:calc(100vw - 30px);max-height:calc(100dvh - 36px);overflow:auto;box-shadow:0 24px 90px #142e5270}.cg-dialog::backdrop{background:#11243d9c;backdrop-filter:blur(3px)}.cg-dialog[open]{display:block}.cg-dialog-head{position:sticky;top:0;z-index:4;display:flex;align-items:center;gap:14px;justify-content:space-between;padding:20px 23px;color:#fff;background:linear-gradient(113deg,#073f82,#0865bd);border-radius:23px 23px 0 0}.cg-dialog-head h2{color:white;margin:0;font-size:24px;overflow-wrap:anywhere;line-height:1.2}.cg-dialog-head p{margin:5px 0 0;color:#e5f1ff;font-size:13px}.cg-dialog-head .cg-avatar{background:#ffffff25;color:white;width:54px;height:54px}.cg-dialog-ident{display:flex;align-items:center;gap:12px;min-width:0}.cg-dialog-ident>div:last-child{min-width:0}.cg-close{display:grid;place-items:center;height:38px;width:38px;border-radius:11px;background:#ffffff22;border:1px solid #ffffff55;color:#fff;text-decoration:none;font-weight:700;font-size:22px;flex:none;line-height:1}.cg-close:hover{background:#ffffff42}
.cg-dialog-body{padding:20px 24px 24px}.cg-tabs{display:flex;gap:7px;flex-wrap:wrap;padding:5px;background:#f0f5fc;border-radius:13px;margin-bottom:20px}.cg-tab{background:transparent;color:#3a5875;font-weight:750;font-size:13px;border:0;border-radius:9px;flex:1;min-width:100px;white-space:normal;padding:11px 8px}.cg-tab[aria-selected="true"]{background:#fff;color:#0753a1;box-shadow:0 3px 10px #173c7215}.cg-tabpanel[hidden]{display:none!important}.cg-section-title{font-size:17px;color:#16314d;margin:0 0 12px}.cg-details{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:10px;margin:0 0 18px}.cg-field{background:#f6f9fd;border:1px solid #e7edf5;border-radius:11px;padding:11px 13px;min-width:0}.cg-field dt{font-size:11px;font-weight:700;color:#61758a;margin:0 0 5px}.cg-field dd{margin:0;font-size:14px;white-space:pre-wrap;overflow-wrap:anywhere}.cg-fields-empty{color:#64768a;font-size:14px}.cg-subcard{padding:15px 16px;border:1px solid #e1e9f2;border-radius:14px;margin:10px 0;background:#fbfdff;overflow-wrap:anywhere}.cg-subcard h3,.cg-subcard h4{margin:0 0 10px}.cg-subcard summary{cursor:pointer;color:#0753a1;font-weight:750}.cg-subcard .cg-details{margin-bottom:10px}.cg-subcard p{margin:6px 0;overflow-wrap:anywhere}.cg-sectionform{margin:12px 0;padding:0;border:0;box-shadow:none;background:transparent}.cg-formgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:5px 14px}.cg-formgrid label{font-size:13px;font-weight:700;color:#34516f}.cg-formgrid textarea{resize:vertical;min-height:85px}.cg-formwide{grid-column:1/-1}.cg-form-actions{display:flex;justify-content:flex-end;gap:10px;flex-wrap:wrap;margin-top:16px}.cg-dialog-footer{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;border-top:1px solid #e2eaf2;margin-top:20px;padding-top:17px}.cg-dialog-footer form{background:none;padding:0;margin:0;box-shadow:none;border:0}.cg-danger{background:#fff1ef;color:#9b2a22;padding:9px 13px;border-radius:10px}.cg-note{padding:12px 14px;background:#eaf3ff;color:#1a4c7c;border-radius:12px;margin:0 0 13px}.cg-fileitem{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}.cg-fileitem span{overflow-wrap:anywhere;flex:1;min-width:130px}.cg-fileitem a{flex:none}.cg-dialog .bookingdetail{padding:14px}.cg-dialog .bookingvalue{white-space:pre-wrap}
@media(max-width:760px){.cg-heading{align-items:flex-start;flex-direction:column;padding:20px}.cg-heading-actions{justify-content:flex-start;flex-wrap:wrap}.cg-grid{gap:12px}.cg-dialog{width:calc(100vw - 16px);max-width:calc(100vw - 16px);max-height:calc(100dvh - 16px);border-radius:17px}.cg-dialog-head{padding:14px 15px;border-radius:17px 17px 0 0}.cg-dialog-head h2{font-size:20px}.cg-dialog-head .cg-avatar{width:42px;height:42px;font-size:15px}.cg-dialog-body{padding:15px}.cg-tabs{gap:4px}.cg-tab{min-width:75px;font-size:12px;padding:9px 5px}}
@media(prefers-reduced-motion:reduce){.cg-card{transition:none}}
</style>'''

CLIENT_GALLERY_PAGE='''
{% macro details_fields(data, keys) %}<dl class="cg-details">{% for k in keys %}{% if data.get(k) not in (none,'',[],{}) and data.get(k) is not none %}<div class="cg-field"><dt>{{k}}</dt><dd>{{data[k]}}</dd></div>{% endif %}{% endfor %}</dl>{% endmacro %}
<div class="client-gallery">
<section class="cg-heading"><div><h2>Clientes</h2><p>{{'Consulte os cadastros de toda a agência.' if commercial else 'Sua carteira de clientes em um só lugar.' if session.role=='agent' else 'Gerencie a carteira de clientes da agência.'}}</p></div>
<div class="cg-heading-actions">{% if session.role=='admin' %}<a class="cg-outline" href="{{url_for('home',m='Carteira de clientes')}}">Repassar clientes</a><a class="cg-outline" href="{{url_for('home',m='Revisar duplicidades')}}">Revisar duplicidades</a>{% endif %}{% if can is not defined or can('Clientes:criar') %}<a class="cg-primary" href="{{url_for('home',m='Clientes',new=1,q=q,offset=offset)}}">＋ Novo cliente</a>{% endif %}</div></section>
{% if not (current or creating) %}{% for msg in get_flashed_messages() %}<p class="cg-note" role="status">{{msg}}</p>{% endfor %}{% endif %}
<div class="cg-toolbar"><form method="get" class="cg-search"><input type="hidden" name="m" value="Clientes"><input name="q" value="{{q}}" placeholder="Buscar cliente, telefone, e-mail, CPF ou vendedor" aria-label="Pesquisar clientes"><button>Buscar</button>{% if q %}<a class="cg-outline" href="{{url_for('home',m='Clientes')}}">Limpar</a>{% endif %}</form><div class="cg-count"><strong>{{filtered_count}}</strong> {{'cliente' if filtered_count==1 else 'clientes'}}{% if q %} encontrados de {{total}}{% endif %}</div></div>
<div class="cg-grid">{% for r in rr %}<a class="cg-card" href="{{url_for('home',m='Clientes',client=r.id,q=q,offset=offset)}}" aria-label="Abrir ficha de {{r.name}}"><div class="cg-card-top"><div class="cg-avatar">{{r.initials}}</div><div class="cg-name"><h3>{{r.name}}</h3><small>{{r.owner or 'Sem responsável'}}</small></div></div><div class="cg-contact">{% if r.data.get('WhatsApp') %}<div><b>WhatsApp</b><span>{{r.data['WhatsApp']}}</span></div>{% endif %}{% if r.data.get('E-mail') %}<div><b>E-mail</b><span>{{r.data['E-mail']}}</span></div>{% endif %}{% if r.data.get('Cidade') %}<div><b>Cidade</b><span>{{r.data['Cidade']}}</span></div>{% endif %}{% if not (r.data.get('WhatsApp') or r.data.get('E-mail') or r.data.get('Cidade')) %}<small>Contato não informado</small>{% endif %}</div><div class="cg-card-foot"><span class="cg-family">{{r.dependents|length}} {{'dependente' if r.dependents|length==1 else 'dependentes'}}</span><span class="cg-open">Abrir ficha ›</span></div></a>{% else %}<div class="cg-empty"><h3>Nenhum cliente encontrado</h3><p>{{'Tente outro nome ou limpe a pesquisa.' if q else 'Os cadastros aparecerão aqui.'}}</p>{% if not q %}{% if can is not defined or can('Clientes:criar') %}<a class="cg-primary" href="{{url_for('home',m='Clientes',new=1)}}">＋ Novo cliente</a>{% endif %}{% endif %}</div>{% endfor %}</div>
{% if filtered_count>per_page %}<div class="cg-pager">{% if offset %}<a class="cg-outline" href="{{url_for('home',m='Clientes',q=q,offset=[offset-per_page,0]|max)}}">‹ Anterior</a>{% endif %}<span class="cg-count">{{offset+1}}–{{[offset+per_page,filtered_count]|min}} de {{filtered_count}}</span>{% if more %}<a class="cg-outline" href="{{url_for('home',m='Clientes',q=q,offset=offset+per_page)}}">Próximos ›</a>{% endif %}</div>{% endif %}
{% if current or creating %}<dialog id="client-ficha" class="cg-dialog" aria-labelledby="client-ficha-title" open>
<div class="cg-dialog-head"><div class="cg-dialog-ident">{% if current %}<div class="cg-avatar">{{current.initials}}</div>{% endif %}<div><h2 id="client-ficha-title">{{'Novo cliente' if creating else current.name}}</h2><p>{{'Preencha o cadastro' if creating else 'Responsável: '+(current.owner or 'Sem responsável')}}</p></div></div><a id="client-ficha-close" class="cg-close" href="{{url_for('home',m='Clientes',q=q,offset=offset)}}" aria-label="Fechar ficha" title="Fechar ficha">×</a></div>
<div class="cg-dialog-body">{% for msg in get_flashed_messages() %}<p class="cg-note" role="status">{{msg}}</p>{% endfor %}{% if creating or editing %}<form method="post" action="/save" class="cg-sectionform"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="module" value="Clientes"><input type="hidden" name="id" value="{{current.id if current else ''}}"><input type="hidden" name="gallery_q" value="{{q}}"><input type="hidden" name="gallery_offset" value="{{offset}}">
{% if commercial and creating %}<label>Vendedor responsável<select name="customer_owner" required><option value="">Selecione o vendedor</option>{% for a in client_agents %}<option value="{{a}}" {{'selected' if a==default_seller else ''}}>{{a}}</option>{% endfor %}</select></label><p class="cg-note">O cadastro e as vendas desta ficha ficarão na carteira do vendedor selecionado.</p>{% endif %}<div class="cg-formgrid">{% for f in edit_fields %}<label {% if f in ('Observações','Observações originais','Preferências') %}class="cg-formwide"{% endif %}>{{f}}{% if f in ('Observações','Observações originais','Preferências') %}<textarea name="{{f}}" rows="3">{{current.data.get(f,'') if current else ''}}</textarea>{% else %}<input name="{{f}}" value="{{current.data.get(f,'') if current else ''}}" {% if f=='Nome' %}required{% endif %} {% if f=='WhatsApp' %}type="tel"{% endif %}>{% endif %}</label>{% endfor %}</div>
<h3>Acompanhantes e dependentes</h3><p class="cg-note">Cadastre cada acompanhante aqui, não em uma nova ficha de cliente.</p>{% if current %}{% for dep in current.dependents %}{% set idx=loop.index0 %}<div class="cg-subcard"><h4>Acompanhante {{loop.index}}</h4><input type="hidden" name="dep_index" value="{{loop.index0}}"><div class="cg-formgrid">{% for key in ['Nome','Nascimento','CPF','Passaporte','Validade do passaporte','Parentesco'] %}<label>{{key}}<input name="dep_{{idx}}_{{key}}" value="{{dep.get(key,'')}}"></label>{% endfor %}</div></div>{% endfor %}<p>Os acompanhantes existentes são preservados.</p>{% endif %}<label>Adicionar acompanhantes (um nome completo por linha)<textarea name="new_companions" rows="4" placeholder="Nome completo do acompanhante"></textarea></label><div class="cg-form-actions"><a class="cg-outline" href="{{url_for('home',m='Clientes',client=current.id,q=q,offset=offset) if current else url_for('home',m='Clientes',q=q,offset=offset)}}">Cancelar</a><button class="cg-primary">Salvar cliente</button></div></form>
{% else %}<div class="cg-tabs" role="tablist" aria-label="Seções da ficha"><button type="button" class="cg-tab" id="cg-tab-cadastro" data-panel="cadastro" role="tab" aria-selected="true" aria-controls="cg-panel-cadastro">Cadastro</button><button type="button" class="cg-tab" id="cg-tab-dependentes" data-panel="dependentes" role="tab" aria-selected="false" aria-controls="cg-panel-dependentes">Acompanhantes ({{current.dependents|length}})</button><button type="button" class="cg-tab" id="cg-tab-reservas" data-panel="reservas" role="tab" aria-selected="false" aria-controls="cg-panel-reservas">Reservas ({{bookings|length}})</button><button type="button" class="cg-tab" id="cg-tab-documentos" data-panel="documentos" role="tab" aria-selected="false" aria-controls="cg-panel-documentos">Documentos ({{documents|length}})</button></div>
<section class="cg-tabpanel" id="cg-panel-cadastro" role="tabpanel" aria-labelledby="cg-tab-cadastro"><h3 class="cg-section-title">Titular do cadastro</h3><div class="cg-summary"><div><b>{{current.dependents|length+1}}</b><small>Pessoas neste cadastro</small></div><div><b>{{bookings|length}}</b><small>Reservas</small></div><div><b>{{documents|length}}</b><small>Documentos</small></div></div><h4>Identificação e documentos</h4>{{details_fields(current.data,['Nome','Nascimento','CPF','Passaporte','Validade do passaporte'])}}<h4>Contato e localização</h4>{{details_fields(current.data,['WhatsApp','E-mail','Cidade'])}}<h4>Preferências e atendimento</h4>{{details_fields(current.data,['Destino','Preferências','Observações','Autorização ofertas WhatsApp'])}}{% if extra_fields %}<details class="cg-subcard"><summary>Outras informações do cadastro</summary>{{details_fields(current.data,extra_fields)}}</details>{% endif %}</section>
<section class="cg-tabpanel" id="cg-panel-dependentes" role="tabpanel" aria-labelledby="cg-tab-dependentes"><h3 class="cg-section-title">Acompanhantes e dependentes do titular</h3><p>Todos os passageiros permanecem na ficha deste titular. Os documentos e as viagens ficam vinculados ao mesmo cadastro.</p>{% for dep in current.dependents %}<div class="cg-subcard"><h4>{{dep.get('Nome') or 'Dependente'}}</h4>{{details_fields(dep,dep.keys()|reject('equalto','Nome')|list if not commercial else passenger_profile_fields)}}</div>{% else %}<p class="cg-fields-empty">Nenhum dependente vinculado.</p>{% endfor %}</section>
<section class="cg-tabpanel" id="cg-panel-reservas" role="tabpanel" aria-labelledby="cg-tab-reservas"><h3 class="cg-section-title">Reservas do cliente</h3>{% if not commercial %}<p>{% if can is not defined or can('Reservas:criar') %}<a class="cg-primary" href="{{url_for('home',m='Reservas',new=1,client_ref=current.id)}}">＋ Nova reserva deste titular</a>{% endif %}</p>{% else %}<p>{% if can is not defined or can('Funil:criar') %}<a class="cg-primary" href="{{url_for('home',m='Funil',new=1,client_ref=current.id)}}">＋ Iniciar atendimento deste titular</a>{% endif %}</p>{% endif %}{% for r in bookings %}<details class="cg-subcard"><summary>{{r.data.get('Destino') or 'Reserva'}}{% if r.data.get('Localizador') %} · {{r.data['Localizador']}}{% endif %}{% if r.data.get('Situação') %} — {{r.data['Situação']}}{% endif %}</summary>{{details_fields(r.data,['Localizador','Destino','Ida','Volta','Valor','Situação','Data da venda','Operadora','Passageiros','Observações'])}}
{% set b=r.booking_view if r.booking_view is defined else r.data.get('Detalhes da reserva') %}{% if b is mapping %}<div class="bookingdetail"><h4>Dados da reserva</h4><dl class="cg-details">{% for key,label in [('ref','Reserva'),('operadora','Operadora'),('dest','Destino'),('aloc','Localizador aéreo'),('ida','Embarque'),('volta','Retorno'),('total','Valor total (R$)'),('cancelamento','Cancelamento'),('protection','Proteção')] %}{% if b.get(key) %}<div class="cg-field"><dt>{{label}}</dt><dd>{{b[key]}}</dd></div>{% endif %}{% endfor %}</dl>
{% if b.get('voucher_notes') %}<article class="cg-subcard"><h3>Informações adicionais e assistência</h3><div class="cg-service-description" style="white-space:pre-wrap">{{b.voucher_notes}}</div></article>{% endif %}{% if b.get('source_pages') %}<details class="cg-subcard"><summary>Voucher original — texto por página ({{b.source_pages|length}} páginas)</summary>{% for vpage in b.source_pages %}<details><summary>Página {{vpage.pagina}}</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:520px;overflow:auto">{{vpage.texto}}</pre></details>{% endfor %}</details>{% elif b.get('source_text') %}<details class="cg-subcard"><summary>Texto extraído do PDF</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere">{{b.source_text}}</pre></details>{% endif %}
{% if b.get('people') and b.people is sequence and b.people is not string %}<h4>Passageiros</h4>{% for p in b.people if p is mapping %}<div class="cg-subcard"><b>{{p.get('Nome') or 'Passageiro'}}</b>{{details_fields(p,passenger_visible_fields)}}</div>{% endfor %}{% endif %}
{% if b.get('hotel_details') %}<h3>Hospedagens</h3><div class="cg-grid">{% for h in b.hotel_details if h is mapping %}<article class="cg-subcard cg-service-card"><small>🏨 Hospedagem {{loop.index}}</small><h4>{{h.get('nome') or 'Hotel a conferir'}}</h4><dl class="cg-details">{% for key,label,kind in hotel_detail_fields if key!='nome' and h.get(key) %}<div class="cg-field"><dt>{{label}}</dt><dd>{{h[key]}}</dd></div>{% endfor %}</dl></article>{% endfor %}</div>{% endif %}
{% if b.get('flight_details') %}<h3>Voos e conexões</h3><div class="cg-grid">{% for f in b.flight_details if f is mapping %}<article class="cg-subcard cg-service-card"><small>✈ {{f.get('trecho') or 'Trecho '+(loop.index|string)}}</small><h4>{{f.get('origem') or 'Origem'}} → {{f.get('destino') or 'Destino'}}</h4><dl class="cg-details">{% for key,label,kind in flight_detail_fields if key!='trecho' and f.get(key) %}<div class="cg-field"><dt>{{label}}</dt><dd>{{f[key]}}</dd></div>{% endfor %}</dl></article>{% endfor %}</div>{% elif b.get('flights') %}<h3>Voos</h3>{% for f in b.flights %}<article class="cg-subcard">{{f}}</article>{% endfor %}{% endif %}
{% if b.get('services') %}<h4>Serviços e passeios</h4>{% for p in b.services if p is mapping %}<div class="cg-subcard"><small>{{p.get('categoria','Serviço')}}</small><h4>{{p.get('nome','Serviço')}}</h4>{{details_fields(p,['data','localizador'])}}<dl class="cg-details">{% for key,label,kind in service_extra_fields if p.get(key) %}<div class="cg-field"><dt>{{label}}</dt><dd>{{p[key]}}</dd></div>{% endfor %}</dl>{% if p.get('detalhes') %}<div class="cg-service-description">{{p.detalhes}}</div>{% endif %}</div>{% endfor %}{% endif %}</div>{% endif %}
<p><a class="cg-outline" href="{{url_for('home',m='Reservas',record=r.id)}}">Abrir reserva</a> {% if can is not defined or (can('Reservas:ver') and can('Arquivos:baixar')) %}<a class="cg-primary" href="{{url_for('voucher_summary',i=r.id)}}" target="_blank" rel="noopener">Voucher resumido / PDF</a>{% endif %}</p></details>{% else %}<p class="cg-fields-empty">Nenhuma reserva vinculada a este cliente.</p>{% endfor %}</section>
<section class="cg-tabpanel" id="cg-panel-documentos" role="tabpanel" aria-labelledby="cg-tab-documentos"><h3 class="cg-section-title">Documentos anexados</h3>{% for d in documents %}<div class="cg-subcard cg-fileitem"><span>{{d.name}}{% if d.reservation %}<small> · Reserva #{{d.reservation}}</small>{% endif %}</span>{% if can is not defined or can('Arquivos:baixar') %}<a class="cg-outline" href="{{url_for('shared_download',i=d.id)}}">Baixar</a>{% endif %}{% if d.readable %}{% if can is not defined or (can('Voucher:importar')) %}<form method="post" action="{{url_for('read_saved_attachment',i=d.id)}}" class="cg-sectionform"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="gallery_q" value="{{q}}"><input type="hidden" name="gallery_offset" value="{{offset}}"><button type="submit" class="cg-outline">Ler e integrar reserva</button></form>{% endif %}{% endif %}</div>{% else %}<p class="cg-fields-empty">Nenhum documento anexado a este cliente.</p>{% endfor %}
{% if can is not defined or (can('Arquivos:enviar')) %}<form class="cg-sectionform cg-subcard" method="post" action="/arquivos-integrados" enctype="multipart/form-data"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="client" value="{{current.id}}"><input type="hidden" name="return_module" value="Clientes"><input type="hidden" name="return_edit" value="{{current.id}}"><input type="hidden" name="gallery_q" value="{{q}}"><input type="hidden" name="gallery_offset" value="{{offset}}"><h4>Enviar documento</h4><label>Reserva (opcional)<select name="reservation"><option value="">Sem reserva</option>{% for r in bookings %}<option value="{{r.id}}">{{r.data.get('Destino') or 'Reserva'}} — {{r.data.get('Localizador') or '#'+r.id|string}}</option>{% endfor %}</select></label><label>Arquivos<input type="file" name="files" multiple required></label><small>Até 5 arquivos de 5 MB cada. PDF, imagens, documentos e planilhas.</small>{% if not commercial %}<label style="display:flex;align-items:center;gap:8px;margin:12px 0">{% if can is not defined or can('Voucher:importar') %}<input type="checkbox" name="auto_booking" value="1" checked style="width:auto;margin:0">{% endif %}Ler automaticamente confirmações de reserva (envio de um arquivo com texto).</label><p class="cg-note">O arquivo fica disponível nas áreas relacionadas. Confira os dados extraídos antes de atualizar reservas e financeiro.</p>{% else %}<label style="display:flex;align-items:center;gap:8px;margin:12px 0">{% if can is not defined or can('Voucher:importar') %}<input type="checkbox" name="auto_booking" value="1" style="width:auto;margin:0">{% endif %}Ler e importar voucher (um arquivo por vez)</label><p class="cg-note">Se marcado, confira os dados da viagem antes de integrar. A carteira e os valores de venda serão mantidos.</p>{% endif %}<div class="cg-form-actions"><button class="cg-primary">Enviar e integrar</button></div></form>{% endif %}</section>
<div class="cg-dialog-footer"><a class="cg-outline" href="{{url_for('home',m='Clientes',q=q,offset=offset)}}">Voltar aos clientes</a><div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">{% if session.role=='admin' %}<form method="post" action="/delete/{{current.id}}" onsubmit="return confirm('Excluir este cliente?')"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="return_module" value="Clientes"><input type="hidden" name="gallery_q" value="{{q}}"><input type="hidden" name="gallery_offset" value="{{offset}}"><button class="cg-danger">Excluir</button></form>{% endif %}{% if can is not defined or can('Clientes:editar') %}<a class="cg-primary" href="{{url_for('home',m='Clientes',edit=current.id,q=q,offset=offset)}}">Editar cadastro</a>{% endif %}</div></div>
{% endif %}</div></dialog>
<script>
(()=>{const modal=document.getElementById('client-ficha'),close=document.getElementById('client-ficha-close');if(!modal)return;
if(typeof modal.showModal==='function'){modal.removeAttribute('open');modal.showModal();}
modal.addEventListener('cancel',event=>{event.preventDefault();location.assign(close.href);});
const tabs=[...modal.querySelectorAll('[role=tab]')];function choose(tab,focus=false){for(const t of tabs){const active=t===tab;t.setAttribute('aria-selected',String(active));t.tabIndex=active?0:-1;const panel=document.getElementById(t.getAttribute('aria-controls'));if(panel)panel.hidden=!active;}if(focus)tab.focus();}
if(tabs.length){const desired=new URLSearchParams(location.search).get('section');choose(tabs.find(t=>t.dataset.panel===desired)||tabs[0]);for(const t of tabs){t.addEventListener('click',()=>choose(t));t.addEventListener('keydown',e=>{const i=tabs.indexOf(t);let n=null;if(e.key==='ArrowRight')n=(i+1)%tabs.length;if(e.key==='ArrowLeft')n=(i+tabs.length-1)%tabs.length;if(e.key==='Home')n=0;if(e.key==='End')n=tabs.length-1;if(n!==null){e.preventDefault();choose(tabs[n],true);}});}}
})();
</script>{% endif %}</div>
'''

def client_card_data(r):
 d=json.loads(r['data']) if isinstance(r['data'],str) else r['data']
 if not isinstance(d,dict):d={}
 name=str(d.get('Nome') or 'Cliente sem nome').strip() or 'Cliente sem nome'
 parts=name.split()
 initials=(parts[0][0]+(parts[-1][0] if len(parts)>1 else parts[0][1:2])).upper()
 deps=d.get('Dependentes vinculados')
 deps=[x for x in deps if isinstance(x,dict)] if isinstance(deps,list) else []
 return dict(id=r['id'],owner=r['owner'],data=d,name=name,initials=initials,dependents=deps)

def client_window_records(current,rows,docs):
 """Only relationships that resolve to the same client and original owner."""
 from collections import defaultdict
 clients={r['id']:r for r in rows if r['module']=='Clientes'}
 byid={r['id']:r for r in rows}
 cid=current['id']
 names=defaultdict(list);originals=defaultdict(list)
 for r in clients.values():
  d=json.loads(r['data']);name=str(d.get('Nome') or '').strip().casefold();original=str(d.get('ID original') or '').strip()
  if name:names[(r['owner'],name)].append(r['id'])
  if original:originals[(r['owner'],original)].append(r['id'])
 by_text_id={str(i):r for i,r in clients.items()}
 related={}
 for r in rows:
  if r['module']=='Clientes':continue
  d=json.loads(r['data']);owner=r['owner'];explicit=d.get('client') or d.get('ID cliente CRM')
  if explicit:
   match=by_text_id.get(str(explicit));related[r['id']]=match['id'] if match and match['owner']==owner else None
  else:
   original=str(d.get('ID cliente original') or '').strip();name=str(d.get('Cliente') or '').strip().casefold()
   ids=originals[(owner,original)] if original else names[(owner,name)] if name else []
   related[r['id']]=ids[0] if len(ids)==1 else None
 bookings=[dict(id=r['id'],data=json.loads(r['data'])) for r in rows if r['module']=='Reservas' and r['owner']==current['owner'] and related.get(r['id'])==cid]
 documents=[]
 for r in docs:
  d=r['meta'];parent=byid.get(crm_record_id(d.get('parent')));client_id=d.get('client')
  if client_id in (None,'') and parent:client_id=related.get(parent['id'])
  if str(client_id)!=str(cid) or r['owner']!=current['owner']:continue
  documents.append(dict(id=r['id'],name=d.get('name') or 'Documento',reservation=d.get('reservation'),legacy=not d.get('client') and bool(parent),readable=os.path.splitext(str(d.get('name') or '').lower())[1] in BOOKING_READ_EXTENSIONS))
 return bookings,documents

def client_gallery():
 role=session.get('role')
 if role not in ('admin','agent','commercial'):abort(403)
 commercial=role=='commercial'
 q=request.args.get('q','').strip()[:300]
 offset=max(0,request.args.get('offset',0,type=int))
 offset=offset//CLIENTS_PER_PAGE*CLIENTS_PER_PAGE
 selected=request.args.get('client',type=int)
 edit=request.args.get('edit',type=int)
 editing=edit is not None
 if editing:selected=edit
 creating=request.args.get('new')=='1'
 if creating and selected is not None:abort(400)
 with db() as c:
  rows=c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND (%s OR owner=%s) ORDER BY id DESC",(role in ('admin','commercial'),session['user'])).fetchall()
 cards=[client_card_data(r) for r in rows]
 current=next((r for r in cards if r['id']==selected),None)
 if selected is not None and current is None:abort(404)
 needle=crm_norm(q)
 def matches(r):
  if not needle:return True
  fields=CLIENT_PUBLIC_FIELDS if commercial else tuple(r['data'].keys())
  lookup=' '.join(str(r['data'].get(k,'')) for k in fields if k not in ('Dados originais JSON','Chave migração','Detalhes da reserva'))
  # Ignore raw historical data when searching. Include formatted and unformatted phone/CPF.
  return needle in crm_norm(r['name']+' '+str(r['owner'] or '')+' '+lookup+' '+ ' '.join(str(p.get('Nome','')) for p in r['dependents'])) or (needle.isdigit() and len(needle)>=4 and any(needle in ''.join(ch for ch in str(r['data'].get(k,'')) if ch.isdigit()) for k in ('WhatsApp','CPF')))
 filtered=sorted((r for r in cards if matches(r)),key=lambda r:(crm_norm(r['name']),r['id']))
 if offset>=len(filtered):offset=max(0,((len(filtered)-1)//CLIENTS_PER_PAGE)*CLIENTS_PER_PAGE)
 bookings=[];documents=[]
 if current and not editing:
  with db() as c:
   # Query only the currently opened client's owner and never load attachment binary data.
   # For sellers, repeat the ownership predicate to prevent access after a concurrent reassignment.
   related_rows=c.execute("SELECT id,module,owner,data FROM records WHERE owner=%s AND (%s OR owner=%s) AND module IN ('Clientes','Reservas','Pós-venda','Documentos')",(current['owner'],role in ('admin','commercial'),session['user'])).fetchall()
   docs=c.execute("SELECT id,owner,data::jsonb - 'content' AS meta FROM records WHERE module='PDF pós-venda' AND owner=%s AND (%s OR owner=%s)",(current['owner'],role in ('admin','commercial'),session['user'])).fetchall()
  if not any(r['module']=='Clientes' and r['id']==current['id'] for r in related_rows):abort(404)
  bookings,documents=client_window_records(current,related_rows,docs)
  for reservation in bookings:reservation['booking_view']=existing_booking_view(reservation['data'])
 fields=list(CLIENT_PUBLIC_FIELDS)
 extra_fields=[]
 if current and not commercial and not editing:
  extra_fields=[k for k in current['data'] if k not in ('Nome','Dependentes vinculados','Dados originais JSON','Chave migração','Detalhes da reserva') and k not in fields and current['data'].get(k) not in (None,'',[],{})]
 client_agents=[]
 if commercial and creating:
  with db() as c:client_agents=[r['name'] for r in c.execute("SELECT name FROM users WHERE role='agent' ORDER BY name")]
 fernandas=[n for n in client_agents if crm_norm(n).startswith('fernanda')]
 default_seller=client_agents[0] if len(client_agents)==1 else fernandas[0] if len(fernandas)==1 else ''
 return page(CLIENT_GALLERY_PAGE,client_agents=client_agents,default_seller=default_seller,commercial=commercial,rr=filtered[offset:offset+CLIENTS_PER_PAGE],total=len(cards),filtered_count=len(filtered),q=q,offset=offset,more=offset+CLIENTS_PER_PAGE<len(filtered),per_page=CLIENTS_PER_PAGE,current=current,creating=creating,editing=editing,display_fields=fields,extra_fields=extra_fields,edit_fields=list(COMMERCIAL_EDIT_FIELDS['Clientes']) if commercial else modules['Clientes'].split(','),bookings=bookings,documents=documents)

TEAM_PAGE='''<section class="modulehero"><div><h2>Equipe e vendedores</h2><p>Gerencie os perfis de acesso da agência.</p></div><a class="btn" href="{{url_for('home',m='Carteira de clientes')}}">Repassar clientes</a></section>
<div class="grid">{% for role in ['agent','commercial','admin'] %}<article><small>{{labels[role]}}</small><h2>{{team|selectattr('role','equalto',role)|list|length}}</h2></article>{% endfor %}</div>
{% for category,message in get_flashed_messages(with_categories=true) %}<article role="{{'alert' if category=='error' else 'status'}}"><b>{{message}}</b></article>{% endfor %}
<article><h3>Configurar Ana Luiza e carteira da Fernanda</h3><p>Altere Ana Luiza para Comercial, mantendo o login e a senha existentes, e repasse toda a base atual de clientes à Fernanda. A operação também move os registros vinculados identificados com segurança.</p>
<form method="post" action="{{url_for('initial_team_setup')}}" onsubmit="return confirm('Confirmar alteração de perfil e transferência de TODA a base atual de clientes à vendedora selecionada?')"><input type="hidden" name="csrf" value="{{session.csrf}}">
<div class="fieldgrid"><label>Usuário de Ana Luiza<select name="commercial_user" required><option value="">Selecione Ana Luiza</option>{% for u in team if u.role in ['commercial','agent'] %}<option value="{{u.name}}" {{'selected' if u.name==ana_default else ''}}>{{u.name}} — {{labels[u.role]}}</option>{% endfor %}</select></label>
<label>Login da vendedora Fernanda<select name="seller" required><option value="">Selecione Fernanda</option>{% for u in team if u.role=='agent' %}<option value="{{u.name}}" {{'selected' if u.name==fernanda_default else ''}}>{{u.name}}</option>{% endfor %}</select></label></div>
<label style="display:flex;gap:8px"><input type="checkbox" name="confirm" value="1" required style="width:auto;margin:4px">Confirmo que toda a base atual, inclusive os clientes de outros vendedores, pertence à Fernanda.</label>
<label style="display:flex;gap:8px"><input type="checkbox" name="credit_admin" value="1" style="width:auto;margin:4px">Também atribuir à Fernanda vendas antigas do administrador que ainda não tenham um vendedor de venda indicado (opcional).</label>
<button>Aplicar configuração</button></form></article>
<div class="fieldgrid"><article><h3>Cadastrar usuário</h3><form method="post" action="/users"><input type="hidden" name="csrf" value="{{session.csrf}}"><label>Login único</label><input name="name" required maxlength="100" autocomplete="off"><label>Senha (mínimo 12 caracteres)</label><input name="password" type="password" minlength="12" maxlength="256" autocomplete="new-password" required><label>Perfil</label><select name="role">{% for role in ['agent','commercial','admin'] %}<option value="{{role}}">{{labels[role]}}</option>{% endfor %}</select><button>Criar usuário</button></form></article>
<article><h3>Permissões por perfil</h3><p><b>Administrador:</b> acesso completo, backups e distribuição de carteiras.</p><p><b>Vendedor:</b> gerencia a própria carteira e reservas, participa do ranking.</p><p><b>Comercial operacional:</b> consulta os clientes, reservas, pós-venda, carteiras por vendedor, ranking de vendas e aniversários de toda a agência; cadastra e edita clientes, cria e movimenta negociações até o fechamento no funil, edita reservas e pós-venda e importa vouchers. Novos clientes ficam com um vendedor ativo; vendas fechadas mantêm o crédito do vendedor. Não administra usuários, repasses, backups ou lançamentos financeiros.</p><a class="btn" href="{{url_for('home',m='Ranking de vendas')}}">Ranking de vendas</a></article></div>
<h3>Equipe cadastrada ({{team|length}})</h3><div class="cg-grid">{% for u in team %}<article class="cg-subcard"><div class="recordtitle"><div><b>{{u.name}}</b><p>{{labels.get(u.role,u.role)}} • {{counts.get(u.name,0)}} cliente(s) na carteira</p></div></div>{% if u.name!='admin' and u.name!=session.user %}<div class="fieldgrid">
<form method="post" action="{{url_for('change_team_role')}}"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="name" value="{{u.name}}"><label>Alterar função</label><select name="role">{% for role in ['agent','commercial','admin'] %}<option value="{{role}}" {{'selected' if u.role==role else ''}}>{{labels[role]}}{{' • acesso completo' if role=='admin' else ''}}</option>{% endfor %}</select><label style="display:flex;align-items:flex-start;gap:8px"><input type="checkbox" name="confirm_admin" value="1" style="width:auto;margin:4px">Confirmo a concessão ou retirada de acesso administrativo completo (somente para mudanças que envolvam Administrador).</label><p class="cg-note">O acesso completo permite editar clientes, reservas e vendas, acessar financeiro, equipe, backups e repasses. O login, a senha e as carteiras existentes não mudam.</p><button>Salvar perfil</button></form>
{% if u.role in ['agent','commercial'] %}<form method="post" action="/users/reset"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="name" value="{{u.name}}"><label>Redefinir senha</label><input type="password" name="password" minlength="12" maxlength="256" autocomplete="new-password" required><button>Salvar nova senha</button></form>{% endif %}</div>{% endif %}{% if u.role in ['agent','commercial'] %}
<details style="margin-top:18px;border:1px solid #d9e6f3;border-radius:14px;padding:14px;background:#f5f9ff"><summary style="cursor:pointer;font-weight:700;color:#0753a1">⚙ Permissões e autorizações individuais — {{'Personalizadas' if u.permissions is not none else 'Padrão da função'}}</summary>
<form method="post" action="{{url_for('change_team_permissions')}}">
<input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="name" value="{{u.name}}"><input type="hidden" name="expected_role" value="{{u.role}}">
<p>Marque as funções que este funcionário pode utilizar. Desmarque as que deseja bloquear. O acesso à carteira continua definido pelo perfil.</p>
<div class="fieldgrid" style="gap:12px;grid-template-columns:repeat(auto-fit,minmax(205px,1fr))">
{% for group,options in catalogs[u.role] %}<fieldset style="border:1px solid #d9e6f3;border-radius:12px;padding:12px;background:#fff;min-width:0"><legend style="font-weight:700;color:#0753a1">{{group}}</legend>{% for key,label in options %}<label style="display:flex;align-items:flex-start;gap:8px;font-size:13px;margin:6px 0"><input style="width:auto;margin:3px 0 0" type="checkbox" name="permissions" value="{{key}}" {{'checked' if key in u.effective_permissions else ''}}> {{label}}</label>{% endfor %}</fieldset>{% endfor %}
</div><p><small>Para cadastrar ou editar, libere também a visualização do módulo. Fechamento e voucher exigem acesso a Reservas. A importação integra os dados vinculados; exclusão, backup, repasse e gestão de usuários permanecem exclusivos do administrador.</small></p>
<div class="recordactions"><button name="mode" value="custom">Salvar permissões</button><button type="submit" name="mode" value="default" class="cg-outline" onclick="return confirm('Restaurar as permissões padrão deste perfil?')">Restaurar padrão</button></div></form></details>{% endif %}
</article>{% endfor %}</div>'''

def team_page():
 if session.get('role')!='admin':abort(403)
 with db() as c:
  team=c.execute('SELECT name,role,permissions FROM users ORDER BY name').fetchall()
  for u in team:u['effective_permissions']=effective_permissions(u['role'],u['permissions'])
  counts={r['owner']:r['total'] for r in c.execute("SELECT owner,COUNT(*) AS total FROM records WHERE module='Clientes' GROUP BY owner")}
 def guess(prefix,roles):
  names=[r['name'] for r in team if r['role'] in roles and ''.join(ch for ch in crm_norm(r['name']) if ch.isalnum()).startswith(prefix)]
  return names[0] if len(names)==1 else ''
 return page(TEAM_PAGE,team=team,counts=counts,labels=ROLE_LABELS,catalogs={r:permission_catalog(r) for r in ('agent','commercial')},ana_default=guess('analuiza',('agent','commercial')),fernanda_default=guess('fernanda',('agent',)))

@app.post('/equipe/perfil')
def change_team_role():
 if session.get('role')!='admin':abort(403)
 name=request.form.get('name','');role=request.form.get('role','')
 if role not in ('agent','commercial','admin'):abort(400)
 if not name or name=='admin' or name==session['user']:
  return team_redirect('A conta administrativa principal e a sua própria conta estão protegidas.','error')
 with db() as c:
  c.execute('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE')
  actor=c.execute('SELECT role FROM users WHERE name=%s',(session['user'],)).fetchone()
  if not actor or actor['role']!='admin':abort(403)
  target=c.execute('SELECT role FROM users WHERE name=%s FOR UPDATE',(name,)).fetchone()
  if not target:return team_redirect('Usuário não encontrado.','error')
  # Require an explicit confirmation whenever full privileges are granted or removed.
  if (role=='admin' or target['role']=='admin') and request.form.get('confirm_admin')!='1':
   return team_redirect('Marque a confirmação de acesso administrativo completo para aplicar a mudança.','error')
  updated=c.execute("UPDATE users SET role=%s,permissions=CASE WHEN role=%s THEN permissions ELSE NULL END WHERE name=%s RETURNING name",(role,role,name)).fetchone()
 if not updated:return team_redirect('Usuário não encontrado ou perfil protegido.','error')
 return team_redirect(f'Perfil de {name} atualizado para {ROLE_LABELS[role]}. As credenciais foram mantidas. Ao trocar de função, as permissões voltam ao padrão do novo perfil.')


@app.post('/equipe/permissoes')
def change_team_permissions():
 if session.get('role')!='admin':abort(403)
 name=request.form.get('name','');mode=request.form.get('mode','')
 if not name or name=='admin' or name==session['user'] or mode not in ('custom','default'):abort(400)
 with db() as c:
  c.execute('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE')
  actor=c.execute('SELECT role FROM users WHERE name=%s',(session['user'],)).fetchone()
  if not actor or actor['role']!='admin':abort(403)
  target=c.execute('SELECT role FROM users WHERE name=%s FOR UPDATE',(name,)).fetchone()
  if not target or target['role'] not in ('agent','commercial'):return team_redirect('Selecione um funcionário não administrador.','error')
  if target['role']!=request.form.get('expected_role'):return team_redirect('A função foi alterada. Confira novamente as permissões.','error')
  proposed=set(request.form.getlist('permissions'))
  if not proposed<=permission_defaults(target['role']):abort(400)
  value=None if mode=='default' else json.dumps(sorted(proposed),ensure_ascii=False)
  c.execute('UPDATE users SET permissions=%s WHERE name=%s',(value,name))
 return team_redirect(f'Permissões de {name} atualizadas. O novo acesso vale na próxima solicitação do funcionário.')

CARTEIRA_PAGE='''<section class="modulehero"><div><h2>Carteira de clientes</h2><p>{{'Consulte os clientes por vendedor responsável.' if session.role=='commercial' else 'Distribua os clientes entre os vendedores sem criar duplicatas.'}}</p></div>{% if session.role=='admin' %}<a class="btn" href="{{url_for('home',m='Vendedores')}}">Equipe</a>{% endif %}</section>
{% for category,message in get_flashed_messages(with_categories=true) %}<article role="{{'alert' if category=='error' else 'status'}}"><b>{{message}}</b></article>{% endfor %}
<div class="grid"><article><small>Total de clientes</small><h2>{{total}}</h2></article><article><small>Vendedores ativos</small><h2>{{agents|length}}</h2></article><article><small>Clientes no filtro</small><h2>{{filtered_count}}</h2></article></div>
<article><h3>Clientes por responsável</h3><div class="fieldgrid">{% for name,n in counts %}<a class="modulelink" href="{{url_for('home',m='Carteira de clientes',owner=name)}}"><b>{{n}}</b> {{name or 'Sem responsável'}}</a>{% endfor %}</div></article>
<form method="get" class="searchbar"><input type="hidden" name="m" value="Carteira de clientes"><label>Carteira atual<select name="owner"><option value="">Todos os responsáveis</option>{% for name,n in counts if name %}<option value="{{name}}" {{'selected' if name==owner else ''}}>{{name}} ({{n}})</option>{% endfor %}</select></label><label>Buscar cliente<input name="q" value="{{q}}" placeholder="Nome, telefone ou e-mail"></label><button>Buscar</button></form>
{% if session.role=='admin' %}<form method="post" action="{{url_for('transfer_clients')}}" onsubmit="return confirm('Confirmar repasse dos clientes para o vendedor selecionado?')"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="source" value="{{owner}}">
<div class="fieldgrid"><label>Vendedor de destino<select name="destination" required><option value="">Selecione o vendedor</option>{% for a in agents %}<option value="{{a}}">{{a}}</option>{% endfor %}</select></label><label>Quantidade a repassar<select name="scope" required><option value="selected">Somente clientes marcados abaixo</option>{% if owner %}<option value="owner">Todos os clientes de {{owner}} (ignora a busca)</option>{% endif %}<option value="all">Toda a base da agência (ignora os filtros)</option></select></label></div>
<label style="display:flex;gap:8px"><input type="checkbox" required name="confirm" value="1" style="width:auto;margin:4px">Confirmo o repasse. O cliente, seus dependentes e os registros ligados identificados serão transferidos.</label>
<p><small>Exibindo {{rr|length}} de {{filtered_count}} clientes do filtro. O crédito de vendas já concluídas é preservado.</small></p>
<label><input type="checkbox" aria-label="Marcar todos desta página" style="width:auto" onclick="document.querySelectorAll('input[name=client_ids]').forEach(x=>x.checked=this.checked)"> Selecionar todos nesta página</label><div class="cg-grid">{% for r in rr %}<div class="cg-card"><label><input type="checkbox" name="client_ids" value="{{r.id}}" style="width:auto"> <strong>{{r.data.get('Nome','Cliente')}}</strong></label><p>{{r.data.get('WhatsApp','Contato não informado')}}</p><small>Responsável: {{r.owner}}</small><a class="cg-outline" href="{{url_for('home',m='Clientes',client=r.id)}}">Abrir ficha</a></div>{% else %}<p>Nenhum cliente encontrado.</p>{% endfor %}</div>
<button>Repassar clientes</button></form>{% else %}
<p class="cg-note">Exibindo {{rr|length}} de {{filtered_count}} clientes do filtro. Somente o administrador pode repassar clientes.</p>
<div class="cg-grid">{% for r in rr %}<a class="cg-card" href="{{url_for('home',m='Clientes',client=r.id)}}"><div class="cg-card-top"><div class="cg-avatar">{{(r.data.get('Nome') or 'Cliente')[:1]|upper}}</div><div class="cg-name"><h3>{{r.data.get('Nome') or 'Cliente'}}</h3><small>{{r.owner or 'Sem responsável'}}</small></div></div><div class="cg-contact">{{r.data.get('WhatsApp') or 'Contato não informado'}}</div><div class="cg-card-foot"><span class="cg-open">Abrir ficha ›</span></div></a>{% else %}<p>Nenhum cliente encontrado.</p>{% endfor %}</div>{% endif %}
<div class="recordactions">{% if offset %}<a class="btn" href="{{url_for('home',m='Carteira de clientes',owner=owner,q=q,offset=[offset-100,0]|max)}}">Anterior</a>{% endif %}{% if more %}<a class="btn" href="{{url_for('home',m='Carteira de clientes',owner=owner,q=q,offset=offset+100)}}">Próximos 100</a>{% endif %}</div>
{% if session.role=='admin' %}<article><h3>Histórico de repasses</h3>{% for r in history %}<p><b>{{r.get('Data','')}} — {{r.get('Clientes transferidos',0)}} cliente(s) → {{r.get('Destino','')}}</b><br><small>Realizado por {{r.get('Administrador','')}} • {{r.get('Registros vinculados',0)}} registros associados</small></p>{% else %}<p>Nenhum repasse registrado.</p>{% endfor %}</article>{% endif %}'''

def carteira_page():
 if session.get('role') not in ('admin','commercial'):abort(403)
 owner=request.args.get('owner','');q=request.args.get('q','').strip();offset=max(0,request.args.get('offset',0,type=int))
 with db() as c:
  agents=[r['name'] for r in c.execute("SELECT name FROM users WHERE role='agent' ORDER BY name")]
  rows=c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' ORDER BY id DESC").fetchall()
  history=[json.loads(r['data']) for r in c.execute("SELECT data FROM records WHERE module='Histórico repasse' ORDER BY id DESC LIMIT 20")] if session['role']=='admin' else []
 from collections import Counter
 counts=Counter(r['owner'] or '' for r in rows);matched=[]
 for r in rows:
  if owner and r['owner']!=owner:continue
  d=json.loads(r['data'])
  if not q or crm_norm(q) in crm_norm(' '.join(str(d.get(k,'')) for k in ('Nome','WhatsApp','E-mail','CPF'))):matched.append(dict(id=r['id'],owner=r['owner'],data=d))
 return page(CARTEIRA_PAGE,agents=agents,counts=sorted(counts.items()),total=len(rows),filtered_count=len(matched),rr=matched[offset:offset+100],owner=owner,q=q,offset=offset,more=offset+100<len(matched),history=history)

def transfer_plan(rows,selected,destination,credit_admin=False,admin_names=()):
 """Map relationships from the original owners, before making any changes."""
 clients={r['id']:r for r in rows if r['module']=='Clientes'}
 selected={i for i in selected if i in clients and clients[i]['owner']!=destination}
 # Index by original owner and stable client ids/names, without ambiguous matches.
 from collections import defaultdict
 by_name=defaultdict(list);by_original=defaultdict(list)
 for i,r in clients.items():
  d=r['data']
  name=crm_norm(d.get('Nome'));original=str(d.get('ID original') or '').strip()
  if name:by_name[r['owner'],name].append(i)
  if original:by_original[r['owner'],original].append(i)
 def id_or_none(v):
  try:return backup_id(v)
  except (ValueError,TypeError):return None
 def resolve(r):
  d=r['data'];owner=r['owner'];explicit=d.get('ID cliente CRM') or d.get('client')
  if explicit:
   i=id_or_none(explicit)
   return i if i in clients and clients[i]['owner']==owner else None
  original=str(d.get('ID cliente original') or '').strip()
  matches=by_original[owner,original] if original else by_name[owner,crm_norm(d.get('Cliente'))]
  return matches[0] if len(matches)==1 else None
 associations={};uncertain=0
 normal=[r for r in rows if r['module'] not in ('Clientes','PDF pós-venda')]
 for r in normal:
  cid=resolve(r)
  if cid:associations[r['id']]=cid
  elif r['owner']!=destination:
   # Count possible selected-client matches that cannot be safely disambiguated.
   d=r['data'];name=crm_norm(d.get('Cliente'));original=str(d.get('ID cliente original') or '').strip()
   possible=by_name[r['owner'],name]+by_original[r['owner'],original]
   if any(i in selected for i in possible):uncertain+=1
 # A legacy post-sale/document can also refer to a known reservation via its original ID.
 reservations=defaultdict(list)
 for r in normal:
  if r['module']!='Reservas' or r['id'] not in associations:continue
  old=str(r['data'].get('ID original') or '').strip()
  if old:reservations[r['owner'],old].append(associations[r['id']])
 for r in normal:
  if r['id'] in associations or r['module'] not in ('Pós-venda','Documentos'):continue
  d=r['data'];old=str(d.get('ID negociação original') or '').strip()
  if old and not (d.get('ID cliente CRM') or d.get('client') or d.get('ID cliente original') or d.get('Cliente')):
   matches=reservations[r['owner'],old]
   if len(matches)==1:associations[r['id']]=matches[0]
 attachments={}
 for r in rows:
  if r['module']!='PDF pós-venda':continue
  d=r['data'];cid=id_or_none(d.get('client'))
  linked_ids=[id_or_none(d.get(k)) for k in ('reservation','parent') if d.get(k) not in (None,'')]
  related={associations.get(i) for i in linked_ids}
  resolved={i for i in related if i is not None}
  if cid is None and len(resolved)==1 and None not in related:cid=next(iter(resolved))
  if cid in selected and clients[cid]['owner']==r['owner'] and (not related or related=={cid}):
   attachments[r['id']]=cid
  elif cid in selected or resolved.intersection(selected):uncertain+=1
 changes=[]
 for i in sorted(selected):changes.append(dict(id=i,client=i,kind='client',owner=clients[i]['owner']))
 for r in normal:
  cid=associations.get(r['id'])
  if cid not in selected:
   if selected and cid in clients and r['owner']==destination and not r['data'].get('ID cliente CRM') and not r['data'].get('client'):
    d=dict(r['data']);d['ID cliente CRM']=str(cid)
    changes.append(dict(id=r['id'],client=cid,kind='pin',data=d,owner=r['owner']))
   continue
  d=dict(r['data']);d['ID cliente CRM']=str(cid)
  if r['module']=='Reservas' and confirmed_sale(d) and not d.get('Vendedor da venda'):
   d['Vendedor da venda']=destination if credit_admin and r['owner'] in admin_names else r['owner']
  changes.append(dict(id=r['id'],client=cid,kind='record',data=d,owner=r['owner']))
 for i,cid in attachments.items():changes.append(dict(id=i,client=cid,kind='attachment',owner=clients[cid]['owner']))
 return changes,uncertain

def transfer_locked(c, destination, scope, source='', selected=(), credit_admin=False):
 # Locking users and records serializes reassignment, role changes and backup restoration.
 c.execute('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE')
 c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
 team={r['name']:r['role'] for r in c.execute('SELECT name,role FROM users')}
 if team.get(destination)!='agent':raise ValueError('Selecione um vendedor válido.')
 rows=[]
 for r in c.execute("SELECT id,module,owner,CASE WHEN module='PDF pós-venda' THEN data::jsonb - 'content' ELSE data::jsonb END AS data FROM records WHERE module=ANY(%s)",(list(TRANSFER_MODULES),)):
  d=r['data'];rows.append(dict(id=r['id'],module=r['module'],owner=r['owner'],data=json.loads(d) if isinstance(d,str) else d))
 clients={r['id']:r for r in rows if r['module']=='Clientes'}
 if scope=='all':chosen=set(clients)
 elif scope=='owner' and source:chosen={i for i,r in clients.items() if r['owner']==source}
 elif scope=='selected':chosen=set(selected)
 else:raise ValueError('Escolha os clientes que deseja repassar.')
 if not chosen:raise ValueError('Nenhum cliente selecionado.')
 if not chosen.issubset(clients):raise ValueError('A seleção contém clientes que não existem mais. Atualize a página.')
 changes,uncertain=transfer_plan(rows,chosen,destination,credit_admin,{n for n,role in team.items() if role=='admin'})
 nclients=0;linked=0
 for change in changes:
  if change['kind']=='client':
   c.execute('UPDATE records SET owner=%s WHERE id=%s',(destination,change['id']));nclients+=1
  elif change['kind']=='pin':
   c.execute('UPDATE records SET data=%s WHERE id=%s',(json.dumps(change['data'],ensure_ascii=False),change['id']))
  elif change['kind']=='attachment':
   # Preserve the original attachment content without reading/copying its base64 into Python.
   c.execute("UPDATE records SET owner=%s,data=jsonb_set(data::jsonb,'{client}',to_jsonb(%s::bigint),true)::text WHERE id=%s",(destination,change['client'],change['id']));linked+=1
  else:
   c.execute('UPDATE records SET owner=%s,data=%s WHERE id=%s',(destination,json.dumps(change['data'],ensure_ascii=False),change['id']));linked+=1
 if nclients:
  from datetime import timezone
  audit={'Data':datetime.now(timezone.utc).astimezone(ZoneInfo('America/Sao_Paulo')).strftime('%d/%m/%Y %H:%M'),'Administrador':session['user'],'Destino':destination,'Clientes transferidos':nclients,'Registros vinculados':linked,'Vínculos a conferir':uncertain}
  c.execute('INSERT INTO records(module,data,owner) VALUES(%s,%s,%s)',('Histórico repasse',json.dumps(audit,ensure_ascii=False),session['user']))
 return nclients,linked,uncertain

def transfer_message(result,destination):
 n,related,uncertain=result
 msg=f'{n} cliente(s) repassado(s) para {destination}; {related} registro(s) vinculado(s) transferido(s).'
 if not n:msg='Os clientes selecionados já estão com o vendedor de destino.'
 if uncertain:msg+=f' {uncertain} vínculo(s) ambíguo(s) ficaram na carteira original para conferência.'
 return msg

@app.post('/carteira/repassar')
def transfer_clients():
 if session.get('role')!='admin':abort(403)
 if request.form.get('confirm')!='1':abort(400)
 destination=request.form.get('destination','');scope=request.form.get('scope','');source=request.form.get('source','')
 try:
  selected=[backup_id(x) for x in request.form.getlist('client_ids')] if scope=='selected' else []
  with db() as c:result=transfer_locked(c,destination,scope,source,selected)
 except ValueError as exc:flash(str(exc),'error')
 except Exception as exc:
  app.logger.error('Repasse de carteira: %s',type(exc).__name__);flash('Não foi possível repassar. Nenhum cliente foi alterado.','error')
 else:flash(transfer_message(result,destination),'success')
 return redirect(url_for('home',m='Carteira de clientes'))

@app.post('/equipe/configurar-comercial')
def initial_team_setup():
 if session.get('role')!='admin':abort(403)
 if request.form.get('confirm')!='1':abort(400)
 commercial=request.form.get('commercial_user','');destination=request.form.get('seller','')
 if not commercial or commercial==destination:return team_redirect('Selecione duas contas diferentes: Ana Luiza e Fernanda.','error')
 try:
  with db() as c:
   c.execute('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE')
   team={r['name']:r['role'] for r in c.execute('SELECT name,role FROM users')}
   if team.get(commercial) not in ('agent','commercial') or team.get(destination)!='agent':
    raise ValueError('Selecione a conta de Ana Luiza e a conta de vendedora da Fernanda.')
   # The role and portfolio are changed in one database transaction.
   c.execute("UPDATE users SET permissions=CASE WHEN role='commercial' THEN permissions ELSE NULL END,role='commercial' WHERE name=%s",(commercial,))
   result=transfer_locked(c,destination,'all',credit_admin=request.form.get('credit_admin')=='1')
 except ValueError as exc:return team_redirect(str(exc),'error')
 except Exception as exc:
  app.logger.error('Configuração comercial: %s',type(exc).__name__)
  return team_redirect('Não foi possível aplicar a configuração. Nenhuma alteração foi efetivada.','error')
 return team_redirect(f'{commercial} agora tem o perfil Comercial. '+transfer_message(result,destination))


# Integração centralizada dos anexos: o binário é armazenado uma única vez.
BOOKING_READ_EXTENSIONS=('.pdf','.jpg','.jpeg','.png','.docx','.xlsx','.csv','.txt')
BOOKING_AUTO_EXTENSIONS=('.pdf','.docx','.xlsx','.csv','.txt')

def crm_record_id(value):
 try:return backup_id(value)
 except (ValueError,TypeError):return None

def insert_record(c,module,data,owner):
 return c.execute('INSERT INTO records(module,data,owner) VALUES(%s,%s,%s) RETURNING id',(module,json.dumps(data,ensure_ascii=False),owner)).fetchone()['id']

def update_record(c,rid,data):
 c.execute('UPDATE records SET data=%s WHERE id=%s',(json.dumps(data,ensure_ascii=False),rid))

def document_index(c,owner,client,client_name,attachment,name,reservation=None,reference='',booking=False):
 # No binary is kept in the catalogue: it references the attachment's CRM id.
 rows=c.execute("SELECT id,data FROM records WHERE module='Documentos' AND owner=%s AND data::jsonb->>'ID arquivo CRM'=%s",(owner,str(attachment))).fetchall()
 if rows:
  old=json.loads(rows[0]['data'])
 else:old={}
 values={'Cliente':client_name,'ID cliente CRM':str(client),'ID arquivo CRM':str(attachment),'Nome do arquivo':name,'Link':'/arquivos-integrados/'+str(attachment)}
 if reservation:values['ID reserva CRM']=str(reservation)
 if reference:values['Referência']=str(reference)
 if booking:values['Tipo']='Confirmação de reserva'
 elif not old.get('Tipo'):values['Tipo']='Arquivo anexado'
 old.update(values)
 if rows:
  update_record(c,rows[0]['id'],old)
  return rows[0]['id']
 return insert_record(c,'Documentos',old,owner)

def store_integrated_attachment(c,owner,client,client_name,raw,name,reservation=None,parent=None,reference='',booking=False,strict_scope=False):
 # The caller holds the client/records lock. Identical uploads for the same
 # customer and reservation reuse the existing object and catalogue entry.
 digest=hashlib.sha256(raw).hexdigest()
 rows=c.execute("SELECT id,data::jsonb - 'content' AS meta FROM records WHERE module='PDF pós-venda' AND owner=%s AND data::jsonb->>'client'=%s AND data::jsonb->>'sha256'=%s",(owner,str(client),digest)).fetchall()
 candidates=[r for r in rows if not parent or r['meta'].get('parent') in (None,'',parent)]
 exact=[r for r in candidates if crm_record_id(r['meta'].get('reservation'))==reservation]
 chosen=exact[0] if exact else None
 if not chosen and reservation is None and len(candidates)==1 and not strict_scope:
  # Refresh/reupload from the customer card retains a prior reservation link.
  chosen=candidates[0]
 elif not chosen and reservation:
  general=[r for r in candidates if not crm_record_id(r['meta'].get('reservation'))]
  if len(general)==1:chosen=general[0]
 if chosen:
  meta=chosen['meta'];aid=chosen['id'];oldrid=crm_record_id(meta.get('reservation'));effective=oldrid or reservation
  if effective and not oldrid:
   c.execute("UPDATE records SET data=jsonb_set(data::jsonb,'{reservation}',to_jsonb(%s::bigint),true)::text WHERE id=%s",(effective,aid))
  if parent and not meta.get('parent'):
   c.execute("UPDATE records SET data=jsonb_set(data::jsonb,'{parent}',to_jsonb(%s::bigint),true)::text WHERE id=%s",(parent,aid))
  document_index(c,owner,client,client_name,aid,meta.get('name') or name,effective,reference,booking)
  return aid,False
 data={'client':client,'reservation':reservation,'name':name,'content':base64.b64encode(raw).decode('ascii'),'sha256':digest}
 if parent:data['parent']=parent
 aid=insert_record(c,'PDF pós-venda',data,owner)
 document_index(c,owner,client,client_name,aid,name,reservation,reference,booking)
 return aid,True

def authorized_attachment(c,attachment,actor,role):
 row=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='PDF pós-venda'",(attachment,)).fetchone()
 if not row or role not in ('admin','agent','commercial') or (role=='agent' and row['owner']!=actor):return None
 data=json.loads(row['data']);cid=crm_record_id(data.get('client'))
 if not cid and crm_record_id(data.get('parent')):
  parent=c.execute("SELECT owner,data FROM records WHERE id=%s AND module='Pós-venda'",(crm_record_id(data['parent']),)).fetchone()
  if parent and parent['owner']==row['owner']:
   clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(row['owner'],)).fetchall()}
   cid=linked_client(json.loads(parent['data']),row['owner'],clients)
 client=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Clientes'",(cid,)).fetchone() if cid else None
 if not client or client['owner']!=row['owner']:return None
 return row,data,client

def attachment_return(cid):
 return redirect(url_for('home',m='Clientes',client=cid,section='documentos',q=request.form.get('gallery_q','')[:300],offset=max(0,request.form.get('gallery_offset',0,type=int))))

def commercial_funnel_payload(payload):
 ctx=payload.get('funnel_context') if isinstance(payload,dict) else None
 return isinstance(ctx,dict) and bool(crm_record_id(ctx.get('client')) and ctx.get('owner') and payload.get('content') and payload.get('voucher_job')=='ready' and isinstance(payload.get('preview'),dict)) and not payload.get('return_new_reservation')

def commercial_voucher_payload(payload):
 return isinstance(payload,dict) and bool(crm_record_id(payload.get('attachment')) and crm_record_id(payload.get('client')) and payload.get('owner') and isinstance(payload.get('preview'),dict)) and not any(payload.get(k) for k in ('funnel_context','return_new_reservation','voucher_job'))

def commercial_review_page(payload,token,error=None):
 if not commercial_voucher_payload(payload):abort(403)
 cid=payload['client']
 with db() as c:found=authorized_attachment(c,payload['attachment'],session['user'],session['role'])
 if not found or found[2]['id']!=cid or found[2]['owner']!=payload['owner']:abort(404)
 customer=json.loads(found[2]['data'])
 preview=payload['preview']
 names=[idx for idx,p in enumerate(preview.get('people',[])) if crm_norm(customer.get('Nome'))==crm_norm(p.get('Nome')) and not booking_person_conflict(customer,p)]
 return page(BOOKING_FORM,preview=preview,token=token,error=error,attached_client=dict(id=cid,name=customer.get('Nome','Cliente')),selected_titular=names[0] if len(names)==1 else -1,review_cancel_url=url_for('home',m='Clientes',client=cid,section='documentos'))

def preview_saved_attachment(attachment,automatic=False,reservation=None):
 from itsdangerous import URLSafeTimedSerializer
 with db() as c:found=authorized_attachment(c,attachment,session['user'],session['role'])
 if not found:abort(404)
 row,meta,client=found;filename=meta.get('name') or 'arquivo.pdf';cid=client['id']
 if session.get('role')=='commercial':
  if os.path.splitext(filename.lower())[1] not in BOOKING_READ_EXTENSIONS:abort(400)
  # An already linked file must stay on its own reservation.
  reservation=reservation or crm_record_id(meta.get('reservation'))
  if not reservation and crm_record_id(meta.get('parent')):
   flash('Este arquivo de pós-venda não está vinculado a uma reserva. Abra a reserva correta para importar o voucher.','error');return attachment_return(cid)
 if reservation:
  if crm_record_id(meta.get('reservation'))!=reservation or os.path.splitext(filename.lower())[1] not in BOOKING_READ_EXTENSIONS:abort(404)
  with db() as c:
   r=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Reservas'",(reservation,)).fetchone()
   clients={x['id']:x for x in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(client['owner'],))}
  if not r or r['owner']!=client['owner'] or linked_client(json.loads(r['data']),client['owner'],clients)!=cid:abort(404)
  original=json.loads(r['data'])
 def back():
  return redirect(url_for('home',m='Reservas',record=reservation)) if reservation else attachment_return(cid)
 try:
  raw=base64.b64decode(meta['content'],validate=True)
  preview=extract_booking(raw,filename,allow_ocr=not automatic)
  has_booking=bool(preview.get('ref') and (preview.get('ida') or preview.get('volta')) and (preview.get('dest') or any(p.get('Nome') for p in preview.get('people',[]))))
  if automatic and not has_booking:
   flash('Arquivo integrado. Nenhuma confirmação de reserva foi identificada automaticamente.');return back()
 except Exception as exc:
  app.logger.warning('Leitura de anexo: %s',type(exc).__name__)
  flash('Arquivo integrado e preservado. A leitura não identificou dados suficientes. O documento permanece disponível para consulta.');return back()
 # The attachment and target are pinned server-side. No binary is duplicated in staging.
 if reservation:
  saved=existing_booking_view(original)
  # Use saved values only for unreadable fields; mismatches remain visible for review.
  for key in ('ref','dest','ida','volta','total','operadora','hotel','hloc','aloc','quarto','regime','hotel_address','checkin','checkout','checkin_date','checkin_time','checkout_date','checkout_time','cancelamento','protection'):
   if not preview.get(key) and saved.get(key) and not (key in ('ida','volta') and 'Mais de uma data de '+('embarque' if key=='ida' else 'desembarque') in preview.get('voucher_date_warning','')):preview[key]=str(saved[key])
  previous_people=saved.get('people',[])
  if not isinstance(previous_people,list):previous_people=[]
  previous_deps=original.get('Dependentes vinculados',[])
  if not isinstance(previous_deps,list):previous_deps=[]
  read_people=[x for x in preview.get('people',[]) if isinstance(x,dict) and x.get('Nome')]
  # Keep the existing confirmed same-reservation passengers visible in the review;
  # they are never silently reassigned or deleted by a partial PDF.
  if not read_people:read_people=[passenger_profile(json.loads(client['data']))]
  try:preview['people']=consolidate_passengers(read_people+[x for x in previous_people+previous_deps if isinstance(x,dict) and x.get('Nome')])[:50]
  except ValueError:preview['people']=read_people[:50]

 payload={'attachment':attachment,'client':cid,'owner':client['owner'],'name':filename,'preview':preview,'return_reservation':reservation}
 with db() as c:
  c.execute("DELETE FROM records WHERE module='PDF importação temporária' AND owner=%s",(session['user'],))
  pending=insert_record(c,'PDF importação temporária',payload,session['user'])
 signer=URLSafeTimedSerializer(app.secret_key,salt='booking-preview')
 token=signer.dumps({'id':pending,'user':session['user']})
 if reservation:return review_return(payload,token)
 if session.get('role')=='commercial':return commercial_review_page(payload,token)
 return page(BOOKING_FORM,preview=preview,token=token,attached_client=dict(id=cid,name=json.loads(client['data']).get('Nome','Cliente')),success=None)

@app.post('/arquivos-integrados/<int:i>/ler-reserva')
def read_saved_attachment(i):
 if session.get('role') not in ('admin','agent','commercial'):abort(403)
 return preview_saved_attachment(i,reservation=request.form.get('reservation',type=int))

def booking_person_conflict(old,new):
 def digits(x):return ''.join(c for c in str(x or '') if c.isdigit())
 for key in ('CPF','Passaporte','Nascimento'):
  a=str(old.get(key) or '').strip();b=str(new.get(key) or '').strip()
  if not a or not b:continue
  if key=='CPF' and digits(a)!=digits(b):return True
  if key=='Passaporte' and crm_norm(a).replace(' ','')!=crm_norm(b).replace(' ',''):return True
  if key=='Nascimento':
   def norm(value):
    for fmt in ('%Y-%m-%d','%d/%m/%Y'):
     try:return datetime.strptime(value[:10],fmt).date().isoformat()
     except ValueError:pass
    return value
   if norm(a)!=norm(b):return True
 return False

def integrate_booking(c,d,payload,actor,role):
 """One transaction: target customer, reservation, after-sale, financial forecast and file index."""
 c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
 source=payload.get('attachment');target=payload.get('client');source_meta=None;owner=actor
 commercial=role=='commercial'
 if commercial and not commercial_voucher_payload(payload):raise ValueError('Importe o voucher pela ficha de um cliente existente.')
 d['people']=consolidate_passengers(d['people'])
 if not d['people']:raise ValueError('Informe o titular da reserva.')
 person=d['people'][0]
 if source:
  found=authorized_attachment(c,source,actor,role)
  if not found:raise ValueError('O arquivo ou o cadastro não está mais disponível.')
  source_row,source_meta,target_row=found
  if target_row['id']!=target or target_row['owner']!=payload.get('owner'):raise ValueError('A carteira do cliente foi alterada. Abra o arquivo novamente.')
  owner=target_row['owner']
  old=json.loads(target_row['data'])
  if crm_norm(old.get('Nome'))!=crm_norm(person.get('Nome')) or booking_person_conflict(old,person):
   raise ValueError('O titular da reserva não coincide com a ficha selecionada. Confira nome e documentos antes de integrar.')
  cid=target_row['id']
 else:
  old=None;cid=None
 rows=c.execute("SELECT id,module,owner,data FROM records WHERE owner=%s AND module IN ('Clientes','Reservas','Pós-venda','Financeiro')",(owner,)).fetchall()
 clients={r['id']:r for r in rows if r['module']=='Clientes'}
 if not source:
  matches=customer_candidates(c,person)
  if len(matches)>1:raise ValueError('Há possíveis cadastros repetidos para o titular. Revise a ficha antes de integrar.')
  if matches:
   row=matches[0]
   if row['owner']!=owner:raise ValueError('Já existe um cadastro correspondente na agência. Solicite o vínculo ao administrador ou importe pela ficha do titular.')
   cid=row['id'];old=json.loads(row['data'])
   if booking_person_conflict(old,person) or not same_person(old,person):raise ValueError('Dados do titular precisam ser conferidos na ficha existente.')
  else:old=passenger_profile(person)
 # Resolve existing reservation before making writes. A selected reservation may
 # never be reassigned to another localizer or a different client.
 ref=str(d['ref']).strip();selected_rid=crm_record_id(source_meta.get('reservation')) if source_meta else None
 if commercial and payload.get('return_reservation') and selected_rid!=payload['return_reservation']:raise ValueError('O vínculo do arquivo mudou. Abra a reserva novamente.')
 reserves=[r for r in rows if r['module']=='Reservas']
 same=[r for r in reserves if ref and str(json.loads(r['data']).get('Localizador') or '').strip().casefold()==ref.casefold()]
 if len(same)>1:raise ValueError('Há mais de uma reserva com este localizador. Revise os registros existentes.')
 existing=same[0] if same else None
 if selected_rid:
  selected=next((r for r in reserves if r['id']==selected_rid),None)
  if not selected or (existing and existing['id']!=selected_rid):raise ValueError('A confirmação não corresponde à reserva selecionada no anexo.')
  oldref=str(json.loads(selected['data']).get('Localizador') or '').strip()
  if oldref and oldref.casefold()!=ref.casefold():raise ValueError('O localizador é diferente do da reserva selecionada.')
  existing=selected
 if existing and (not cid or linked_client(json.loads(existing['data']),owner,clients)!=cid):
  raise ValueError('Este localizador pertence a outro cliente ou o vínculo é ambíguo. Nenhuma alteração foi feita.')
 if payload.get('return_reservation') and (not existing or existing['id']!=payload['return_reservation']):
  raise ValueError('O PDF não corresponde à reserva que está aberta.')
 if existing:
  previous=json.loads(existing['data'])
  d=preserve_booking_details(previous,d)
  if commercial and not d.get('total'):d['total']=str(previous.get('Valor da confirmação') or previous.get('Valor') or '')
  previous_booking=previous.get('Detalhes da reserva')
  previous_people=previous_booking.get('people',[]) if isinstance(previous_booking,dict) else []
  if not isinstance(previous_people,list):previous_people=[]
  previous_deps=previous.get('Dependentes vinculados',[])
  if not isinstance(previous_deps,list):previous_deps=[]
  d['people']=consolidate_passengers(d['people']+[x for x in previous_people+previous_deps if isinstance(x,dict) and x.get('Nome')])

 # Preserve existing identity, contact fields and prior dependents.
 for key in PASSENGER_PROFILE_KEYS-{'Nome'}:
  if person.get(key) and (not old.get(key) or key=='Validade do passaporte'):old[key]=person[key]
 if not old.get('Destino'):old['Destino']=d.get('dest','')
 old['Dependentes vinculados']=merge_companions(old.get('Dependentes vinculados',[]),[passenger_profile(p) for p in d['people'][1:]],old)
 if cid:update_record(c,cid,old)
 else:cid=insert_record(c,'Clientes',old,owner)
 name=old.get('Nome') or person['Nome'];names=', '.join(x['Nome'] for x in d['people'])
 note='Hotel: '+d['hotel']+' / '+d['hloc']+' | Aéreo: '+d['aloc']+' | '+'; '.join(d['flights'])+' | '+'; '.join(x['nome']+' / '+x['localizador'] for x in d['services'])+' | '+d['protection']
 common={'Cliente':name,'Destino':d['dest'],'Localizador':ref,'Ida':d['ida'],'Volta':d['volta'],'Passageiros':names,'Dependentes vinculados':d['people'][1:],'Observações da confirmação':note,'ID cliente CRM':str(cid),'Detalhes da reserva':d}
 if existing:
  rid=existing['id'];reservation=json.loads(existing['data'])
  # Historical status, seller attribution and manual notes are not overwritten.
  reservation.update(common)
  if not commercial or d['total']:reservation['Valor da confirmação']=d['total']
  if reservation.get('ID funil CRM'):reservation['Documentação da viagem']='Voucher conferido'
  if not commercial and not confirmed_sale(reservation):reservation['Valor']=d['total']
  if not reservation.get('Observações'):reservation['Observações']=note
  update_record(c,rid,reservation)
 else:
  reservation=dict(common,Valor=d['total'],Situação='A conferir',Observações=note)
  rid=insert_record(c,'Reservas',reservation,owner)
 # Find post-sale/financial records only when their customer or explicit reservation id agrees.
 def associated(r):
  x=json.loads(r['data']);explicit=crm_record_id(x.get('ID reserva CRM'))
  if explicit:return explicit==rid and linked_client(x,owner,clients)==cid
  if not existing or not ref:return False
  return linked_client(x,owner,clients)==cid and (str(x.get('Localizador') or '').strip().casefold()==ref.casefold() or (r['module']=='Financeiro' and str(x.get('Descrição') or '').startswith('Reserva '+ref+' — ')))
 posts=[r for r in rows if r['module']=='Pós-venda' and associated(r)]
 if len(posts)>1:raise ValueError('Mais de um pós-venda para esta reserva. Revise os registros antes de integrar.')
 if posts:
  pid=posts[0]['id'];post=json.loads(posts[0]['data']);post.update(common);post['ID reserva CRM']=str(rid)
  if not post.get('Observações'):post['Observações']=note
  update_record(c,pid,post)
 else:pid=insert_record(c,'Pós-venda',dict(common,**{'ID reserva CRM':str(rid),'Data':d['ida'],'Etapa':'Documentação a conferir','Operadora':d.get('operadora','') or 'Não informada','Observações':note}),owner)
 financial=[r for r in rows if r['module']=='Financeiro' and associated(r)] if not commercial else []
 forecasts=[r for r in financial if crm_norm(json.loads(r['data']).get('Tipo'))=='receita prevista']
 if len(forecasts)>1:raise ValueError('Há mais de uma previsão financeira para esta reserva. Confira antes de integrar.')
 if forecasts:
  f=json.loads(forecasts[0]['data'])
  if not confirmed_sale(f) and crm_norm(f.get('Situação')) not in ('cancelado','cancelada','quitado','quitada','liquidado','liquidada','recebido','recebida') and not confirmed_sale(reservation):
   f.update({'Descrição':'Reserva '+ref+' — '+names,'Valor':d['total'],'Cliente':name,'ID cliente CRM':str(cid),'ID reserva CRM':str(rid)});update_record(c,forecasts[0]['id'],f)
 elif not commercial and not financial and not confirmed_sale(reservation):
  insert_record(c,'Financeiro',{'Descrição':'Reserva '+ref+' — '+names,'Tipo':'Receita prevista','Valor':d['total'],'Situação':'A conferir','Cliente':name,'ID cliente CRM':str(cid),'ID reserva CRM':str(rid)},owner)
 # Optional explicit sale confirmation after forecast creation: never mark a payment received.
 if not commercial and payload.get('confirm_sale') and not confirmed_sale(reservation) and not cancelled_reservation(reservation):
  reservation['Situação']='Confirmada'
  if not reservation.get('Vendedor da venda'):reservation['Vendedor da venda']=owner
  if not any(reservation.get(k) for k in ('Data da venda','Data de venda','Data Venda','Data venda')):
   reservation['Data da venda']=datetime.now(ZoneInfo('America/Sao_Paulo')).date().isoformat()
  update_record(c,rid,reservation)
 # Reuse the exact attachment and only change its references; do not reupload bytes.
 if source:
  source_meta.update({'client':cid,'reservation':rid,'parent':pid})
  update_record(c,source,source_meta);aid=source
  document_index(c,owner,cid,name,aid,source_meta['name'],rid,ref,True)
 else:
  raw=base64.b64decode(payload['content'],validate=True)
  aid,_=store_integrated_attachment(c,owner,cid,name,raw,payload['name'],rid,pid,ref,True)
 return cid,rid,aid,bool(existing)

# Unified identity rules: no separate customer creation for accompanying travelers.
def person_document(value):
 return ''.join(ch for ch in crm_norm(value) if ch.isalnum())

def shared_document(a,b):
 for key in ('CPF','Passaporte'):
  av=person_document(a.get(key));bv=person_document(b.get(key))
  if av and av==bv:return True
 return False

def same_person(a,b):
 if booking_person_conflict(a,b):return False
 name=crm_norm(a.get('Nome'))
 return bool(shared_document(a,b) or (name and name==crm_norm(b.get('Nome'))))

def potential_duplicate(a,b):
 return shared_document(a,b) or same_person(a,b)

def customer_candidates(c,person,exclude=None):
 return [r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes'") if r['id']!=exclude and potential_duplicate(json.loads(r['data']),person)]

def consolidate_passengers(people):
 if not isinstance(people,list) or any(not isinstance(p,dict) for p in people):raise ValueError('Revise os passageiros da reserva.')
 result=[]
 for person in people:
  if not str(person.get('Nome') or '').strip():continue
  person=dict(person)
  if any(shared_document(x,person) and (booking_person_conflict(x,person) or crm_norm(x.get('Nome'))!=crm_norm(person.get('Nome'))) for x in result):raise ValueError('Documento repetido com nomes ou dados conflitantes entre passageiros. Confira os dados.')
  matches=[x for x in result if same_person(x,person)]
  if len(matches)>1:raise ValueError('Passageiro com identidade ambígua. Confira o cadastro.')
  if matches:
   for key,value in person.items():
    if value and not matches[0].get(key):matches[0][key]=value
  else:result.append(person)
 return result

def merge_companions(previous,new,titular):
 if not isinstance(previous,list):raise ValueError('Revise os acompanhantes existentes.')
 return consolidate_passengers([dict(titular)]+previous+new)[1:]

def companion_names(text):
 return [{'Nome':line.strip()[:180]} for line in str(text or '').splitlines() if line.strip()][:100]

def fingerprint(person):
 return tuple(crm_norm(person.get(k)) for k in ('Nome','CPF','Passaporte','Nascimento'))

LINKED_MODULES={'Reservas','Pós-venda','Documentos','Financeiro','Funil','Cotações'}
GLOBAL_GALLERY_CSS='''<style>
.cg-passenger-editor,.cg-passenger-card{padding:20px;border:1px solid #dde7f5;border-radius:20px;background:#fff;box-shadow:0 3px 12px #17386108;min-width:0}.cg-passenger-editor{margin:12px 0}.cg-passenger-heading{display:flex;align-items:center;gap:12px;margin-bottom:14px}.cg-passenger-heading h4{margin:0!important;overflow-wrap:anywhere}.cg-passenger-heading>div{flex:1;min-width:0}.cg-passenger-heading small{color:#0753a1;font-weight:700}.cg-passenger-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:14px}.cg-passenger-card .cg-details{grid-template-columns:repeat(auto-fit,minmax(130px,1fr))}.cg-passenger-editor details summary{font-weight:700;color:#0753a1;cursor:pointer}.cg-passenger-editor details .cg-formgrid{margin-top:15px}.cg-passenger-card dd{white-space:pre-wrap;overflow-wrap:anywhere}
</style><style>
.cg-booking-services .cg-subcard{padding:18px}.cg-services-grid{grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:14px;margin:14px 0}.cg-service-card{margin:0!important;align-self:stretch}.cg-service-card h4{margin:10px 0;color:#12375d;font-size:17px;overflow-wrap:anywhere}.cg-service-heading{display:flex;align-items:center;gap:14px;margin-bottom:14px}.cg-service-heading h4{margin:0;color:#0753a1}.cg-service-icon{display:grid;place-items:center;width:44px;height:44px;background:#eaf2ff;border-radius:14px;font-size:24px}.cg-service-description{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f8ff;padding:12px;border-radius:12px;margin-top:8px}.cg-service-flight{background:#f4f8ff;border-radius:12px;padding:12px;margin-top:8px;white-space:pre-wrap;overflow-wrap:anywhere}.cg-service-flight small{font-weight:700;color:#0753a1}.cg-dialog-body .cg-services-grid .cg-subcard{min-width:0}
</style>
<style>
.cg-summary{display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:12px;margin:14px 0 20px}.cg-summary>div{background:#f1f6ff;border:1px solid #dbe7f4;padding:16px;border-radius:16px}.cg-summary b{font-size:25px;color:#0753a1;display:block}.cg-summary small{color:#536980;display:block}.cg-record-card{min-height:208px}.cg-record-card .cg-card-foot{margin-top:auto}.cg-record-card .cg-contact{overflow-wrap:anywhere}.cg-record-grid{margin:18px 0}.cg-detail-links{display:flex;gap:10px;flex-wrap:wrap;margin:12px 0}.cg-dialog-body pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:350px;overflow:auto}.cg-dialog-body h4{margin:18px 0 8px;color:#0753a1}.cg-fields-empty{padding:10px 0}.modulehero,.dashhead,.wa-hero{border-radius:22px;box-shadow:0 5px 18px #12375d10}.grid article,.fieldgrid article,.dashcharts article{border:1px solid #e0e8f2;border-radius:20px;box-shadow:0 4px 14px #12375d08}.cg-subcard>summary{cursor:pointer}.cg-subcard summary strong{color:#0753a1}.cg-card label{font-size:13px}.cg-attachment-section{margin-top:22px}.cg-attachment-section summary{font-size:17px;font-weight:700;cursor:pointer;color:#0753a1}.cg-record-card .cg-name h3{overflow-wrap:anywhere}.cg-record-grid .cg-card{padding:20px}
</style>'''
RECORD_GALLERY_PAGE='''
{% macro fields(data,keys) %}<dl class="cg-details">{% for k in keys if data.get(k) not in (none,'',[],{}) %}<div class="cg-field"><dt>{{k}}</dt><dd>{% if data[k] is mapping or (data[k] is sequence and data[k] is not string) %}<pre>{{data[k]|tojson(indent=2)}}</pre>{% else %}{{data[k]}}{% endif %}</dd></div>{% endfor %}</dl>{% endmacro %}
<div class="client-gallery"><section class="cg-heading"><div><h2>{{m}}</h2><p>{{description}}{% if session.role=='commercial' %} • Atendimento de toda a agência{% endif %}</p></div>{% if session.role!='commercial' %}<div class="cg-heading-actions">{% if (m=='Reservas' or m=='Pós-venda') and (can is not defined or (can('Importar reserva PDF:ver') and can('Voucher:importar'))) %}<a class="cg-outline" href="{{url_for('home',m='Importar reserva PDF')}}">Importar confirmação</a>{% endif %}{% if can is not defined or can(m ~ ':criar') %}<a class="cg-primary" href="{{url_for('home',m=m,new=1,q=q,offset=offset)}}">＋ Novo registro</a>{% endif %}</div>{% elif m in ('Reservas','Pós-venda') and (can is not defined or (can('Clientes:ver') and can('Voucher:importar'))) %}<div class="cg-heading-actions"><a class="cg-outline" href="{{url_for('home',m='Clientes')}}">Importar voucher pelo titular</a></div>{% endif %}</section>
{% if not (current or creating) %}{% for msg in get_flashed_messages() %}<p class="cg-note" role="status">{{msg}}</p>{% endfor %}{% endif %}
<div class="cg-toolbar"><form method="get" class="cg-search"><input type="hidden" name="m" value="{{m}}"><input name="q" value="{{q}}" placeholder="Pesquisar {{m|lower}}" aria-label="Pesquisar"><button>Buscar</button>{% if q %}<a class="cg-outline" href="{{url_for('home',m=m)}}">Limpar</a>{% endif %}</form><div class="cg-count"><strong>{{count}}</strong> registros</div></div>
<div class="cg-grid cg-record-grid">{% for r in rr %}<a class="cg-card cg-record-card" href="{{url_for('home',m=m,record=r.id,q=q,offset=offset)}}"><div class="cg-card-top"><div class="cg-avatar">{{r.initials}}</div><div class="cg-name"><h3>{{r.title}}</h3><small>{{r.owner or 'Sem responsável'}}</small></div></div><div class="cg-contact">{% for k in summary_keys if r.data.get(k) not in (none,'',[],{}) %}<div><b>{{k}}</b><span>{{r.data[k]}}</span></div>{% endfor %}</div><div class="cg-card-foot"><span class="cg-family">{{r.data.get('Situação') or r.data.get('Etapa') or ('#'+r.id|string)}}</span><span class="cg-open">Abrir ficha ›</span></div></a>{% else %}<div class="cg-empty"><h3>Nenhum registro encontrado</h3><p>{{'Tente outra pesquisa.' if q else 'Seus registros aparecerão aqui.'}}</p></div>{% endfor %}</div>
{% if count>24 %}<div class="cg-pager">{% if offset %}<a class="cg-outline" href="{{url_for('home',m=m,q=q,offset=[offset-24,0]|max)}}">‹ Anterior</a>{% endif %}<span>{{offset+1}}–{{[offset+24,count]|min}} de {{count}}</span>{% if offset+24<count %}<a class="cg-outline" href="{{url_for('home',m=m,q=q,offset=offset+24)}}">Próximos ›</a>{% endif %}</div>{% endif %}
{% if current or creating %}<dialog id="record-ficha" class="cg-dialog" open><div class="cg-dialog-head"><div class="cg-dialog-ident"><div class="cg-avatar">{{current.initials if current else '+'}}</div><div><h2>{{current.title if current else 'Novo registro'}}</h2><p>{{m}}{% if current %} · {{current.owner}}{% endif %}</p></div></div><a id="record-close" class="cg-close" href="{{url_for('home',m=m,q=q,offset=offset)}}" aria-label="Fechar ficha">×</a></div>
<div class="cg-dialog-body">{% for msg in get_flashed_messages() %}<p class="cg-note" role="status">{{msg}}</p>{% endfor %}
{% if m=='Reservas' and preview %}'''+BOOKING_REVIEW_FIELDS+'''{% else %}
{% if m=='Reservas' and creating and (can is not defined or (can('Voucher:importar') and can('Arquivos:enviar'))) %}<section class="cg-subcard"><h3>Importar PDF da reserva</h3><p>Ou preencha os dados manualmente abaixo.</p><form method="post" action="{{url_for('booking_pdf')}}" enctype="multipart/form-data" class="cg-sectionform"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="from_reservas" value="1"><label>Confirmação da reserva em PDF<input name="pdf" type="file" accept=".pdf,application/pdf" required></label><button class="cg-primary">Importar e conferir PDF</button></form></section>{% endif %}
{% if creating or editing %}<form class="cg-sectionform" method="post" action="/save" {% if m=='Funil' %}enctype="multipart/form-data"{% endif %}><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="module" value="{{m}}"><input type="hidden" name="id" value="{{current.id if current else ''}}"><input type="hidden" name="gallery_q" value="{{q}}"><input type="hidden" name="gallery_offset" value="{{offset}}">
{% if linked %}<label>Titular do cadastro<select name="client_ref" {{'required' if m=='Funil' or (m=='Reservas' and creating) else ''}}><option value="">Selecione o cliente</option>{% for c in clients %}<option value="{{c.id}}" {{'selected' if c.id==client_ref else ''}}>{{c.name}} · {{c.owner}} (#{{c.id}})</option>{% endfor %}</select></label><p class="cg-note">Escolha a ficha do titular para vincular a reserva, seus passageiros e documentos. Não crie um cliente para cada viajante.</p>{% if m=='Funil' and (can is not defined or (can('Funil:fechar') and can('Voucher:importar') and can('Arquivos:enviar'))) %}<section class="cg-subcard"><h3>Importar arquivo para leitura do voucher</h3><p>Escolha o voucher ou confirmação da viagem. A leitura identifica datas de embarque e desembarque, titular, acompanhantes e serviços. Confira os dados antes de confirmar o fechamento. Selecione um cliente existente ou deixe em branco para identificar o titular pelo documento.</p><label>Voucher (até 5 MB)<input type="file" name="voucher" accept=".pdf,.jpg,.jpeg,.png,.docx,.xlsx,.csv,.txt"></label><button class="cg-primary" type="submit" formaction="{{url_for('funnel_voucher')}}" formnovalidate>Importar e ler voucher</button></section>{% endif %}{% endif %}
<div class="cg-formgrid">{% for k in edit_fields %}<label {% if 'Observações' in k or k in ('Descrição','Serviços','Aéreo') %}class="cg-formwide"{% endif %}>{{'Data de embarque' if m=='Funil' and k=='Ida' else 'Data de desembarque / retorno' if m=='Funil' and k=='Volta' else k}}{% if m=='Funil' and k=='Etapa' %}<select name="Etapa">{% for stage in funnel_stages %}<option {{'selected' if stage==funnel_selected_stage else ''}}>{{stage}}</option>{% endfor %}</select>{% elif m=='Funil' and k in ('Ida','Volta','Próximo contato','Data da venda') %}<input type="date" name="{{k}}" value="{{edit_values.get(k,'')}}">{% elif 'Observações' in k or k=='Descrição' or k in ('Serviços','Aéreo') %}<textarea name="{{k}}" rows="3">{{edit_values.get(k,'') if current else ''}}</textarea>{% else %}<input name="{{k}}" value="{{edit_values.get(k,'') if current else ''}}" {% if k=='Localizador' and m=='Reservas' %}placeholder="Número ou código da reserva"{% endif %}>{% endif %}</label>{% endfor %}</div>
{% if m=='Reservas' %}<label>Adicionar acompanhantes desta reserva (um nome completo por linha)<textarea name="new_companions" rows="4"></textarea></label>{% if agents %}<label>Vendedor da venda<select name="sale_owner"><option value="">Manter atribuição</option>{% for a in agents %}<option value="{{a}}" {{'selected' if current and current.data.get('Vendedor da venda')==a else ''}}>{{a}}</option>{% endfor %}</select></label>{% endif %}{% endif %}
<div class="cg-form-actions"><a class="cg-outline" href="{{url_for('home',m=m,record=current.id,q=q,offset=offset) if current else url_for('home',m=m,q=q,offset=offset)}}">Cancelar</a><button class="cg-primary">Salvar registro</button></div></form>
{% else %}
{% if m=='Reservas' and (can is not defined or (can('Voucher:importar') and can('Arquivos:enviar'))) %}<section class="cg-subcard"><h3>Incluir voucher / confirmação da reserva</h3>{% if client_ref %}<p>Envie o voucher: confira primeiro embarque, desembarque, titular e acompanhantes. O arquivo e os dados confirmados ficam vinculados a esta reserva e ao cadastro do cliente.</p>{% if can is not defined or (can('Arquivos:enviar')) %}<form method="post" action="/arquivos-integrados" enctype="multipart/form-data" class="cg-sectionform"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="client" value="{{client_ref}}"><input type="hidden" name="reservation" value="{{current.id}}"><input type="hidden" name="return_module" value="Reservas"><input type="hidden" name="return_edit" value="{{current.id}}">{% if can is not defined or can('Voucher:importar') %}<input type="hidden" name="auto_booking" value="1">{% endif %}<label>Voucher ou confirmação (até 5 MB)<input name="files" type="file" accept=".pdf,.jpg,.jpeg,.png,.docx,.xlsx,.csv,.txt" required></label><button class="cg-primary">Importar e conferir voucher</button></form>{% endif %}{% else %}<p>Vincule a ficha ao titular antes de importar a confirmação.</p>{% if can is not defined or can('Reservas:editar') %}<a class="cg-primary" href="{{url_for('home',m='Reservas',edit=current.id)}}">Vincular titular</a>{% endif %}{% endif %}</section>{% endif %}
{% if client_ref %}<div class="cg-subcard"><h4>Ficha do titular</h4><p>Este registro está vinculado ao cadastro do cliente.</p><a class="cg-primary" href="{{url_for('home',m='Clientes',client=client_ref)}}">Abrir ficha do cliente</a></div>{% endif %}
<h3 class="cg-section-title">Informações do registro</h3>{{fields(current.data,detail_keys)}}
{% if current.data.get('Dependentes vinculados') and not booking_view %}<h3>Acompanhantes desta reserva</h3>{% for p in current.data['Dependentes vinculados'] if p is mapping %}<div class="cg-subcard"><b>{{p.get('Nome','Passageiro')}}</b>{{fields(p,['Nascimento','CPF','Passaporte','Validade do passaporte','Parentesco'])}}</div>{% endfor %}{% endif %}
{% if booking_view is mapping %}
{% set b=booking_view %}<section class="cg-booking-services">{% if can is not defined or can('Arquivos:baixar') %}<p><a class="cg-primary" href="{{url_for('voucher_summary',i=current.id)}}" target="_blank" rel="noopener">Voucher resumido / PDF</a></p>{% endif %}<h3 class="cg-section-title">Datas principais da viagem</h3><div class="cg-grid"><article class="cg-subcard"><small>Embarque / ida</small><h3>{{b.get('ida') or 'A confirmar no voucher'}}</h3></article><article class="cg-subcard"><small>Desembarque / retorno</small><h3>{{b.get('volta') or 'A confirmar no voucher'}}</h3></article></div>
{% if b.get('people') %}<h3>Passageiros desta reserva ({{b.people|length}})</h3><p>Informações individuais. Os serviços gerais estão detalhados em separado.</p><div class="cg-grid cg-passenger-grid">{% for p in b.people if p is mapping and p.get('Nome') %}<article class="cg-subcard cg-passenger-card"><div class="cg-passenger-heading"><span class="cg-avatar">{{p.Nome[:1]|upper}}</span><div><h4>{{p.Nome}}</h4><small>{{'Titular' if loop.first else 'Acompanhante '+(loop.index0|string)}}</small></div></div><h4>Dados pessoais e documentos</h4>{{fields(p,passenger_profile_fields)}}{% if p.get('Bilhete aéreo') or p.get('Localizador individual') or p.get('Assento') or p.get('Bagagem') or p.get('Quarto individual') or p.get('Voucher individual') or p.get('Valor individual') or p.get('Categoria tarifária') or p.get('Serviços individuais') or p.get('Observações do passageiro') %}<h4>Dados individuais da viagem</h4>{{fields(p,['Bilhete aéreo','Localizador individual','Assento','Bagagem','Quarto individual','Voucher individual','Valor individual','Categoria tarifária','Serviços individuais','Observações do passageiro'])}}{% else %}<p class="cg-note">Nenhum serviço individual informado; consulte os serviços gerais da reserva.</p>{% endif %}</article>{% endfor %}</div>{% endif %}
<h3 class="cg-section-title">Serviços contratados e detalhes da viagem</h3>
{% if b.get('hotel_details') %}<h3>Hospedagens</h3><div class="cg-grid">{% for h in b.hotel_details if h is mapping %}<article class="cg-subcard cg-service-card"><small>🏨 Hospedagem {{loop.index}}</small><h4>{{h.get('nome') or 'Hotel a conferir'}}</h4><dl class="cg-details">{% for key,label,kind in hotel_detail_fields if key!='nome' and h.get(key) %}<div class="cg-field"><dt>{{label}}</dt><dd>{{h[key]}}</dd></div>{% endfor %}</dl></article>{% endfor %}</div>{% endif %}
{% if b.get('flight_details') %}<h3>Voos e conexões</h3><div class="cg-grid">{% for f in b.flight_details if f is mapping %}<article class="cg-subcard cg-service-card"><small>✈ {{f.get('trecho') or 'Trecho '+(loop.index|string)}}</small><h4>{{f.get('origem') or 'Origem'}} → {{f.get('destino') or 'Destino'}}</h4><dl class="cg-details">{% for key,label,kind in flight_detail_fields if key!='trecho' and f.get(key) %}<div class="cg-field"><dt>{{label}}</dt><dd>{{f[key]}}</dd></div>{% endfor %}</dl></article>{% endfor %}</div>{% elif b.get('flights') %}<h3>Voos</h3>{% for f in b.flights %}<article class="cg-subcard">{{f}}</article>{% endfor %}{% endif %}
{% if b.get('services') %}<div class="cg-grid cg-services-grid">{% for v in b.services if v is mapping %}<article class="cg-subcard cg-service-card"><small class="cg-family">{{v.get('categoria') or 'Serviço adicional'}}</small><h4>{{v.get('nome','Serviço')}}</h4><dl class="cg-details">{% if v.get('data') %}<div class="cg-field"><dt>Data de utilização</dt><dd>{{v.data}}</dd></div>{% endif %}{% if v.get('localizador') %}<div class="cg-field"><dt>Localizador / código</dt><dd>{{v.localizador}}</dd></div>{% endif %}{% for key,label,kind in service_extra_fields if v.get(key) %}<div class="cg-field"><dt>{{label}}</dt><dd>{{v[key]}}</dd></div>{% endfor %}</dl>{% if v.get('detalhes') %}<div class="cg-service-description">{{v.detalhes}}</div>{% endif %}</article>{% endfor %}</div>{% endif %}
{% if b.get('protection') or b.get('cancelamento') %}<article class="cg-subcard"><div class="cg-service-heading"><span class="cg-service-icon">🛡</span><h4>Seguro, proteção e condições</h4></div><dl class="cg-details">{% if b.get('protection') and b.protection not in (b.get('services',[])|map(attribute='nome')|list) %}<div class="cg-field"><dt>Seguro / proteção</dt><dd>{{b.protection}}</dd></div>{% endif %}{% if b.get('cancelamento') %}<div class="cg-field"><dt>Cancelamento</dt><dd>{{b.cancelamento}}</dd></div>{% endif %}</dl></article>{% endif %}
{% if not (b.get('hotel') or b.get('flights') or b.get('aloc') or b.get('services') or b.get('protection') or b.get('cancelamento')) %}<div class="cg-subcard"><p>Não há serviços detalhados neste registro.{% if session.role!='commercial' %} Importe a confirmação da viagem ou preencha os campos de serviços na edição da ficha.{% endif %}</p></div>{% endif %}
{% if b.get('voucher_notes') %}<article class="cg-subcard"><h3>Informações adicionais e assistência</h3><div class="cg-service-description" style="white-space:pre-wrap">{{b.voucher_notes}}</div></article>{% endif %}{% if b.get('source_pages') %}<details class="cg-subcard"><summary>Voucher original — texto por página ({{b.source_pages|length}} páginas)</summary>{% for vpage in b.source_pages %}<details><summary>Página {{vpage.pagina}}</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere;max-height:520px;overflow:auto">{{vpage.texto}}</pre></details>{% endfor %}</details>{% elif b.get('source_text') %}<details class="cg-subcard"><summary>Texto extraído do PDF</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere">{{b.source_text}}</pre></details>{% endif %}
</section>
{% else %}
{% set b=current.data.get('Detalhes da reserva') %}{% if b is mapping %}<div class="bookingdetail"><h3>Confirmação de reserva</h3>{{fields(b,['ref','dest','operadora','hotel','hloc','aloc','ida','volta','total','checkin','checkout','quarto','cancelamento','protection'])}}</div>{% endif %}
{% endif %}
{% if linked %}<h3>Documentos vinculados</h3>
{% if session.role=='commercial' and m in ('Reservas','Pós-venda') %}{% if client_ref %}{% if can is not defined or (can('Arquivos:enviar')) %}<form class="cg-sectionform cg-subcard" method="post" action="{{url_for('shared_upload')}}" enctype="multipart/form-data"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="client" value="{{client_ref}}"><input type="hidden" name="return_module" value="{{m}}"><input type="hidden" name="return_edit" value="{{current.id}}">{% if m=='Reservas' %}<input type="hidden" name="reservation" value="{{current.id}}">{% endif %}<h4>Incluir arquivos</h4><label>Documentos da viagem<input type="file" name="files" multiple required accept=".pdf,.png,.jpg,.jpeg,.webp,.doc,.docx,.xls,.xlsx,.csv,.txt"></label><small>Até 5 arquivos de 5 MB cada. PDF, imagens, documentos e planilhas.</small>{% if m=='Pós-venda' %}<label style="display:flex;align-items:center;gap:8px">{% if can is not defined or can('Voucher:importar') %}<input type="checkbox" name="auto_booking" value="1" style="width:auto;margin:0">{% endif %}Ler e importar voucher da reserva vinculada (um arquivo por vez)</label>{% endif %}<p class="cg-note">Os arquivos serão vinculados ao titular e ao registro aberto, mantendo o responsável original. Não alteram os valores da venda.</p><button class="cg-primary">Enviar e vincular</button></form>{% endif %}{% else %}<p class="cg-note">A ficha ainda não tem um titular vinculado com segurança. Peça ao responsável para vincular o cadastro antes de enviar arquivos.</p>{% endif %}{% endif %}{% for d in (shared_docs_by_record.get(current.id,[]) if shared_docs_by_record is defined else []) %}<div class="cg-subcard cg-fileitem"><span>{{d.name}}</span>{% if can is not defined or can('Arquivos:baixar') %}<a class="cg-outline" href="{{url_for('shared_download',i=d.id)}}">Baixar</a>{% endif %}{% if m=='Reservas' and d.reservation==current.id and d.name.lower().endswith('.pdf') %}{% if can is not defined or (can('Voucher:importar')) %}<form method="post" action="{{url_for('read_saved_attachment',i=d.id)}}" class="cg-sectionform"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="reservation" value="{{current.id}}"><button class="cg-outline">Ler e integrar PDF</button></form>{% endif %}{% endif %}</div>{% else %}<p>Nenhum documento diretamente vinculado.</p>{% endfor %}{% if client_ref %}<a class="cg-outline" href="{{url_for('home',m='Clientes',client=client_ref,section='documentos')}}">{{'Abrir documentos do titular' if session.role=='commercial' else 'Enviar arquivo pela ficha do titular'}}</a>{% endif %}{% endif %}
<div class="cg-dialog-footer"><a class="cg-outline" href="{{url_for('home',m=m,q=q,offset=offset)}}">Voltar</a><div class="cg-detail-links">{% if session.role=='admin' %}<form method="post" action="/delete/{{current.id}}" onsubmit="return confirm('Excluir este registro?')"><input type="hidden" name="csrf" value="{{session.csrf}}"><input type="hidden" name="return_module" value="{{m}}"><button class="cg-danger">Excluir</button></form>{% endif %}{% if can is not defined or can(m ~ ':editar') %}<a class="cg-primary" href="{{url_for('home',m=m,edit=current.id,q=q,offset=offset)}}">Editar ficha</a>{% endif %}</div></div>
{% endif %}{% endif %}</div></dialog><script>(()=>{const d=document.getElementById('record-ficha'),a=document.getElementById('record-close');if(d&&typeof d.showModal==='function'){d.removeAttribute('open');d.showModal();}if(d)d.addEventListener('cancel',e=>{e.preventDefault();location.assign(a.href);});})();</script>{% endif %}</div>
'''

def summarized_voucher_data(data,show_documents=False):
 """Use persisted, verified reservation data only. No parsing or AI on print."""
 b=existing_booking_view(data)
 def fmt(value):
  value=str(value or '').strip()
  if len(value)==10 and value[4]=='-' and value[7]=='-':
   try:return date.fromisoformat(value).strftime('%d/%m/%Y')
   except ValueError:pass
  return value
 def fields(record,pairs):
  return [(label,fmt(record[key])) for key,label in pairs if record.get(key)]
 personal=[]
 for p in b.get('people',[]):
  if not isinstance(p,dict) or not p.get('Nome'):continue
  row=fields(p,[('Nascimento','Nascimento'),('Tipo de passageiro','Categoria'),('Bilhete aéreo','Bilhete'),('Localizador individual','Localizador'),('Assento','Assento'),('Bagagem','Bagagem')])
  for key in ('CPF','Passaporte'):
   if p.get(key):
    val=str(p[key])
    row.append((key,val if show_documents else '•••• '+val[-2:]))
  personal.append({'name':p['Nome'],'role':'Titular' if not personal else 'Acompanhante','fields':row})
 hotels=[{'name':h.get('nome') or 'Hospedagem','fields':fields(h,[('localizador','Localizador'),('endereco','Endereço'),('quarto','Acomodação'),('regime','Regime alimentar'),('checkin_date','Check-in'),('checkin_time','Horário'),('checkout_date','Check-out'),('checkout_time','Horário'),('noites','Noites'),('contato','Contato')])} for h in b.get('hotel_details',[]) if isinstance(h,dict) and any(h.values())]
 flights=[{'name':' → '.join(v for v in (f.get('origem'),f.get('destino')) if v) or f.get('trecho') or 'Voo','fields':fields(f,[('trecho','Trecho'),('companhia','Companhia'),('numero','Voo'),('localizador','Localizador'),('saida_data','Data de saída'),('saida_hora','Horário de saída'),('chegada_data','Data de chegada'),('chegada_hora','Horário de chegada'),('bagagem','Bagagem'),('classe','Classe'),('apresentacao','Apresentação')])} for f in b.get('flight_details',[]) if isinstance(f,dict) and any(f.values())]
 for f,card in zip([f for f in b.get('flight_details',[]) if isinstance(f,dict) and any(f.values())],flights):
  note=str(f.get('observacoes') or '')
  if 'sugerida' in crm_norm(note) or 'nao consta na tabela' in crm_norm(note):card['fields'].append(('Atenção',note[:500]))
 services=[]
 for v in b.get('services',[]):
  if not isinstance(v,dict) or not v.get('nome'):continue
  details=[('data','Data'),('horario','Horário'),('horario_fim','Retorno'),('localizador','Localizador'),('fornecedor','Fornecedor'),('contato','Contato'),('ponto_encontro','Encontro / embarque'),('origem_servico','Origem'),('destino_servico','Destino'),('apolice','Apólice'),('plano','Plano'),('vigencia_fim','Fim da vigência'),('cobertura','Cobertura'),('situacao_servico','Situação'),('detalhes','Instruções')]
  services.append({'name':v.get('nome'),'role':v.get('categoria','Serviço'),'fields':fields(v,details)})
 return {'dest':b.get('dest') or 'Viagem','main':fields(b,[('ref','Reserva'),('operadora','Operadora'),('ida','Embarque'),('volta','Retorno'),('aloc','Localizador aéreo geral')]),'passengers':personal,'hotels':hotels,'flights':flights,'services':services,'protection':b.get('protection') if not any(x['name']==b.get('protection') for x in services) else '', 'condition':b.get('cancelamento','')}

VOUCHER_SUMMARY_PAGE='''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Voucher resumido | Clube Turismo</title>
<style>body{margin:0;font:15px/1.5 system-ui,sans-serif;color:#143253;background:#eff5fb}*{box-sizing:border-box}main{max-width:940px;margin:24px auto;background:white;border-radius:18px;padding:30px;box-shadow:0 6px 30px #16324b15}header{padding:24px;background:linear-gradient(120deg,#06386c,#075ca6);color:white;border-radius:13px;border-bottom:6px solid #ffdc42}header h1{margin:8px 0 2px;font-size:30px}header small{font-weight:700;letter-spacing:.06em;color:#ffe56b}h2{font-size:18px;margin:24px 0 8px;border-bottom:1px solid #cbdced;padding-bottom:6px;color:#0753a1}h3{margin:0 0 5px;font-size:15px;color:#12375d}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:10px}.card{padding:12px;border:1px solid #dce7f2;border-radius:10px;break-inside:avoid;overflow-wrap:anywhere}dl{margin:0;display:grid;grid-template-columns:minmax(100px,auto) 1fr;gap:3px 9px;font-size:13px}dt{color:#516b84}dd{margin:0;font-weight:600;white-space:pre-wrap}.toolbar{display:flex;flex-wrap:wrap;gap:9px;align-items:center;margin-bottom:14px}.btn,button{padding:10px 14px;border:0;border-radius:8px;background:#0753a1;color:white;text-decoration:none;font:inherit;cursor:pointer}.secondary{background:#e8f0fb;color:#0753a1}.note{font-size:12px;color:#516b84;margin-top:22px}footer{margin-top:20px;border-top:2px solid #ffcf32;padding-top:10px} @media (max-width:600px){main{margin:0;padding:16px}.grid{grid-template-columns:1fr}} @media print{@page{size:A4;margin:12mm}body{background:white;color:#17324d;font-size:12px}main{max-width:none;margin:0;padding:0;box-shadow:none}header{background:#fff;color:#0753a1;border:2px solid #0753a1;border-bottom:5px solid #ffcf32}header small{color:#0753a1}.toolbar{display:none!important}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}h2{break-after:avoid}.card{break-inside:avoid}footer{break-inside:avoid}header h1{font-size:23px}}
</style><main><div class="toolbar"><button onclick="window.print()">Imprimir / salvar em PDF</button><a class="btn secondary" href="{{url_for('voucher_summary',i=record_id,documentos='0' if show_documents else '1')}}">{{'Ocultar números dos documentos' if show_documents else 'Mostrar documentos completos (uso interno)'}}</a><a class="btn secondary" href="{{back}}">Voltar ao CRM</a></div>
<header><small>CLUBE TURISMO • CRM</small><h1>Voucher resumido</h1><div>{{v.dest}}</div></header>
{% macro values(pairs) %}<dl>{% for label,value in pairs %}<dt>{{label}}</dt><dd>{{value}}</dd>{% endfor %}</dl>{% endmacro %}
{% if v.main %}<h2>Dados da viagem</h2><article class="card">{{values(v.main)}}</article>{% endif %}
{% for title,items in [('Passageiros',v.passengers),('Voos e conexões',v.flights),('Hospedagem',v.hotels),('Passeios e serviços',v.services)] %}{% if items %}<h2>{{title}}</h2><div class="grid">{% for x in items %}<article class="card"><h3>{{x.name}}</h3>{% if x.role %}<small>{{x.role}}</small>{% endif %}{{values(x.fields)}}</article>{% endfor %}</div>{% endif %}{% endfor %}
{% if v.protection or v.condition %}<h2>Seguro e condições</h2><article class="card">{{v.protection}}{% if v.condition %}<p>{{v.condition}}</p>{% endif %}</article>{% endif %}
<footer><b>Clube Turismo</b><p class="note">Resumo de consulta elaborado com os dados salvos no CRM. Não substitui os vouchers, bilhetes oficiais, apólices ou instruções das operadoras. Confira datas e horários com os documentos originais antes do embarque. Campos não informados não foram inventados.{% if not show_documents %} Números de CPF e passaporte parcialmente ocultados.{% else %} Contém documentos pessoais: utilize somente para finalidade autorizada.{% endif %}</p></footer></main></html>'''

@app.get('/voucher-resumido/<int:i>')
def voucher_summary(i):
 require_permission('Arquivos:baixar')
 with db() as c:
  row=c.execute("SELECT id,module,owner,data FROM records WHERE id=%s AND module IN ('Reservas','Pós-venda')",(i,)).fetchone()
  if not row or (session['role']=='agent' and row['owner']!=session['user']):abort(404)
  require_permission(row['module']+':ver')
  data=json.loads(row['data'])
  if row['module']=='Pós-venda':
   rid=crm_record_id(data.get('ID reserva CRM'))
   if rid:
    booking=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Reservas' AND owner=%s",(rid,row['owner'])).fetchone()
    if booking:data=json.loads(booking['data'])
 show=request.args.get('documentos')=='1'
 return render_template_string(VOUCHER_SUMMARY_PAGE,v=summarized_voucher_data(data,show),record_id=i,show_documents=show,back=url_for('home',m=row['module'],record=i))


def record_gallery(m, records):
 q=request.args.get('q','').strip()[:300]
 o=max(0,request.args.get('offset',0,type=int))//24*24
 edit=request.args.get('edit',type=int)
 selected=edit if edit is not None else request.args.get('record',type=int)
 creating=request.args.get('new')=='1'
 if session.get('role')=='commercial' and ((edit is not None and m not in COMMERCIAL_EDIT_FIELDS) or (creating and m not in COMMERCIAL_CREATE_MODULES) or (request.args.get('review') and (m!='Reservas' or not selected))):abort(403)
 if creating and selected is not None:abort(400)
 visible=[r for r in records if r['module']==m]
 def card(r):
  d=r['data']
  t=str(next((d[k] for k in ('Destino','Nome','Cliente','Descrição','Título','Documento','Meta','Assunto','Tipo') if d.get(k)),m+' #'+str(r['id'])))
  return dict(r,title=t,initials=''.join(x[0] for x in t.split()[:2]).upper() or 'CT')
 current=next((card(r) for r in visible if r['id']==selected),None)
 if selected is not None and not current:abort(404)
 filtered=[card(r) for r in visible if crm_norm(q) in crm_norm(json.dumps(r['data'],ensure_ascii=False)+' '+str(r['owner']))]
 o=min(o,max(0,(len(filtered)-1)//24*24))
 linked=m in LINKED_MODULES
 customers={r['id']:dict(r,data=json.dumps(r['data'],ensure_ascii=False)) for r in records if r['module']=='Clientes'}
 client_ref=linked_client(current['data'],current['owner'],customers) if current and linked else request.args.get('client_ref',type=int) if linked and creating else None
 if client_ref not in customers:client_ref=None
 clients=sorted([client_card_data(r) for r in customers.values() if creating or not current or current['owner']==r['owner']], key=lambda c:crm_norm(c['name']))
 agents=[]
 if m=='Reservas' and session['role']=='admin':
  with db() as c:agents=[u['name'] for u in c.execute("SELECT name FROM users WHERE role='agent' ORDER BY name")]
 all_fields=modules[m].split(',')
 if session.get('role')=='commercial':all_fields=list(COMMERCIAL_EDIT_FIELDS[m])
 if m=='Funil':all_fields=[k for k in all_fields if k!='Cliente']
 if m=='Reservas' and creating:all_fields=[k for k in all_fields if k not in ('Cliente','Passageiros')]
 details=list(dict.fromkeys(all_fields+list(current['data']) if current else all_fields))
 details=[k for k in details if k not in ('Dependentes vinculados','Detalhes da reserva','Dados originais JSON','Chave migração')]
 summaries={'Reservas':['Cliente','Localizador','Ida','Volta','Valor','Passageiros'],'Pós-venda':['Cliente','Localizador','Ida','Volta','Etapa'],'Financeiro':['Tipo','Valor','Vencimento','Situação'],'Documentos':['Cliente','Nome','Tipo','Referência'],'Leads':['Nome','WhatsApp','Etapa','Destino'],'Funil':['Cliente','Etapa','Valor','Próximo contato']}
 token=request.args.get('review','')[:1000] if m=='Reservas' else ''
 preview=load_reservation_review(token,selected,creating) if token else None
 if token and not preview:flash('A leitura expirou ou não está disponível. Envie o PDF novamente.','error')
 selected_titular=-1
 if preview:
  title_name=json.loads(customers[client_ref]['data']).get('Nome','') if client_ref else ''
  candidates=[idx for idx,p in enumerate(preview.get('people',[])) if title_name and crm_norm(title_name)==crm_norm(p.get('Nome'))]
  explicit_titles=[p for p in preview.get('people',[]) if p.get('_voucher_role')=='Titular']
  title_conflict=bool(title_name and explicit_titles and (len(explicit_titles)!=1 or crm_norm(explicit_titles[0].get('Nome'))!=crm_norm(title_name)))
  if title_conflict:preview['voucher_title_warning']='O titular mencionado no voucher não coincide com a ficha selecionada. Confira o arquivo e selecione o titular correto antes de integrar.'
  elif len(candidates)==1:selected_titular=candidates[0]
  elif not title_name and len(explicit_titles)==1:selected_titular=preview['people'].index(explicit_titles[0])
  elif not title_name and preview.get('people') and preview['people'][0].get('Nome') and not explicit_titles:selected_titular=0
 review_cancel_url=url_for('home',m=m,record=selected,q=q,offset=o) if selected else url_for('home',m=m,new=1,q=q,offset=o)
 booking_view=existing_booking_view(current['data']) if current and m in ('Reservas','Pós-venda') else None
 edit_values=dict(current['data']) if current else {}
 if m=='Funil':
  for k in ('Ida','Volta','Próximo contato','Data da venda'):
   if edit_values.get(k):edit_values[k]=passenger_date(edit_values[k]) or edit_values[k]
 if booking_view:
  for field,key in RESERVATION_DETAIL_FIELDS.items():
   if not edit_values.get(field) and booking_view.get(key):edit_values[field]=booking_view[key]
  if not edit_values.get('Aéreo'):edit_values['Aéreo']='\n'.join(booking_view.get('flights',[]))
  if not edit_values.get('Serviços'):edit_values['Serviços']='\n'.join(v['nome'] for v in booking_view.get('services',[]))
  details=[k for k in details if k not in RESERVATION_DETAIL_FIELDS and k not in ('Aéreo','Serviços','Serviços contratados')]

 desc={'Reservas':'Cada viagem em uma ficha, com os passageiros vinculados ao titular.','Pós-venda':'Acompanhe documentos, embarques e serviços de cada reserva.','Documentos':'Consulte os arquivos vinculados a clientes e viagens.'}
 return page(RECORD_GALLERY_PAGE,m=m,description=desc.get(m,'Consulte, pesquise e abra as fichas de trabalho.'),rr=filtered[o:o+24],q=q,offset=o,count=len(filtered),current=current,preview=preview,token=token,review_cancel_url=review_cancel_url,selected_titular=selected_titular,booking_view=booking_view,edit_values=edit_values,creating=creating,editing=edit is not None,clients=clients,client_ref=client_ref,linked=linked,edit_fields=all_fields,funnel_stages=FUNNEL_STAGES,funnel_selected_stage='Fechamento' if m=='Funil' and request.args.get('closing')=='1' else funnel_stage(edit_values.get('Etapa')),detail_keys=details,summary_keys=summaries.get(m,all_fields[:5]),agents=agents)

def duplicate_review():
 if session['role']!='admin':abort(403)
 with db() as c:rows=c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' ORDER BY id").fetchall()
 # Index by names and official documents; never combine people solely by shared contact.
 from collections import defaultdict
 index=defaultdict(list);parsed={}
 for r in rows:
  d=json.loads(r['data']);parsed[r['id']]=d
  for k in ('Nome','CPF','Passaporte'):
   value=crm_norm(d.get(k)) if k=='Nome' else person_document(d.get(k))
   if value:index[k,value].append(r)
 candidates={}
 for items in index.values():
  for a in items:
   for b in items:
    if a['id']<b['id'] and potential_duplicate(parsed[a['id']],parsed[b['id']]):candidates[a['id'],b['id']]=(client_card_data(a),client_card_data(b))
 return page('''<section class="cg-heading"><div><h2>Revisar possíveis duplicidades</h2><p>Confira cadastros que correspondem à mesma identidade. Nenhuma ficha é apagada automaticamente.</p></div><a class="cg-outline" href="{{url_for('home',m='Clientes')}}">Voltar aos clientes</a></section><p>{{count}} pares para revisão.</p><div class="cg-grid">{% for a,b in pairs %}<article class="cg-card"><h3>{{a.name}} / {{b.name}}</h3><p>{{a.owner}} · {{b.owner}}</p><div class="cg-detail-links"><a class="cg-outline" href="{{url_for('home',m='Clientes',client=a.id)}}">Ficha #{{a.id}}</a><a class="cg-outline" href="{{url_for('home',m='Clientes',client=b.id)}}">Ficha #{{b.id}}</a></div><p>Confira os documentos e o histórico antes de corrigir.</p></article>{% else %}<div class="cg-empty">Nenhuma possível duplicidade de identidade encontrada.</div>{% endfor %}</div>''',count=len(candidates),pairs=list(candidates.values())[:200])

# Upgrade existing records in the background, without creating customers, sales
# or financial entries. Every reservation is independently resumable.
import threading
HISTORIC_VOUCHER_VERSION='2026-12-17-v4-adaptativo'
_refresh_thread_lock=threading.Lock()
_refresh_thread=None

def voucher_refresh_table(c):
 c.execute("""CREATE TABLE IF NOT EXISTS crm_voucher_refresh (
 reservation BIGINT PRIMARY KEY, version TEXT NOT NULL, status TEXT NOT NULL,
 detail TEXT NOT NULL DEFAULT '', updated_at TIMESTAMPTZ DEFAULT now())""")
 c.execute("""CREATE TABLE IF NOT EXISTS crm_voucher_refresh_files (
 attachment BIGINT NOT NULL,version TEXT NOT NULL,reservation BIGINT,
 status TEXT NOT NULL,detail TEXT NOT NULL DEFAULT '',updated_at TIMESTAMPTZ DEFAULT now(),
 PRIMARY KEY(attachment,version))""")

def voucher_refresh_status(c,rid,status,detail=''):
 c.execute("""INSERT INTO crm_voucher_refresh(reservation,version,status,detail)
 VALUES(%s,%s,%s,%s) ON CONFLICT(reservation) DO UPDATE SET
 version=excluded.version,status=excluded.status,detail=excluded.detail,updated_at=now()""",
 (rid,HISTORIC_VOUCHER_VERSION,status,detail[:500]))

def historic_file_status(c,aid,rid,status,detail=''):
 # A positively matched file must not be overwritten by a later unrelated
 # candidate's failed read. Both results stay version-specific.
 c.execute("""INSERT INTO crm_voucher_refresh_files(attachment,version,reservation,status,detail)
 VALUES(%s,%s,%s,%s,%s) ON CONFLICT(attachment,version) DO UPDATE SET
 reservation=excluded.reservation,status=excluded.status,detail=excluded.detail,updated_at=now()
 WHERE crm_voucher_refresh_files.status<>'integrado' OR excluded.status='integrado'""",
 (aid,HISTORIC_VOUCHER_VERSION,rid,status,detail[:500]))

def historical_read_source(booking):
 """Reuse original retained pages with the exact same current reader.
 The archived text is evidence, not a source of invented booking identifiers."""
 pages=booking.get('source_pages')
 if isinstance(pages,list):
  texts=[str(x.get('texto') or '') for x in pages[:30] if isinstance(x,dict) and x.get('texto')]
 else:texts=[]
 if not texts and isinstance(booking.get('source_text'),str):texts=[booking['source_text']]
 if not texts:return None
 # This supplier reads page boundaries explicitly (e.g. passenger, hotel,
 # flight and service sections), and the general reader supports plain text.
 specific=cativa_voucher_detail(texts)
 if specific is not None:return complete_detailed_voucher(specific,texts)
 joined='\n'.join(texts)[:140000]
 parsed=extract_booking(joined.encode('utf-8'),'voucher-historico.txt',allow_ocr=False)
 return complete_detailed_voucher(parsed,texts)

def historical_pin_attachment(c,attachment,rid,cid,owner,reference):
 """Pin an old general client file only after positive voucher validation.
 No binary is copied and no additional customer, reservation or invoice is created."""
 meta=attachment['meta']
 if (meta.get('client') and crm_record_id(meta.get('client'))!=cid) or (meta.get('reservation') and crm_record_id(meta.get('reservation'))!=rid):return False
 if crm_record_id(meta.get('client'))!=cid or crm_record_id(meta.get('reservation'))!=rid:
  c.execute("""UPDATE records SET data=jsonb_set(jsonb_set(data::jsonb,'{client}',to_jsonb(%s::bigint),true),'{reservation}',to_jsonb(%s::bigint),true)::text
   WHERE id=%s AND owner=%s AND module='PDF pós-venda'""",(cid,rid,attachment['id'],owner))
 # Synchronize an existing document catalogue entry only if its explicit
 # associations are compatible; never create an extra record for the file.
 for link in c.execute("SELECT id,data FROM records WHERE module='Documentos' AND owner=%s AND data::jsonb->>'ID arquivo CRM'=%s",(owner,str(attachment['id']))):
  old=json.loads(link['data']);new=dict(old)
  dc=crm_record_id(old.get('ID cliente CRM'));dr=crm_record_id(old.get('ID reserva CRM'))
  if (old.get('ID cliente CRM') and dc!=cid) or (old.get('ID reserva CRM') and dr!=rid):continue
  new.setdefault('ID cliente CRM',str(cid));new.setdefault('ID reserva CRM',str(rid))
  if not new.get('ID cliente CRM'):new['ID cliente CRM']=str(cid)
  if not new.get('ID reserva CRM'):new['ID reserva CRM']=str(rid)
  if reference and not new.get('Referência'):new['Referência']=reference
  if new!=old:update_record(c,link['id'],new)
 return True

def historical_ref(value):
 return ''.join(ch for ch in crm_norm(value) if ch.isalnum())

def historical_document_matches(parsed,original,client,explicit=False):
 """Never add a voucher from another trip or another person automatically."""
 ref=historical_ref(original.get('Localizador') or existing_booking_view(original).get('ref'))
 newref=historical_ref(parsed.get('ref'))
 if ref and newref and ref!=newref:return False
 # An unattached file must prove the same reservation and passenger.
 people=[p for p in parsed.get('people',[]) if isinstance(p,dict) and p.get('Nome')]
 title=[p for p in people if p.get('_voucher_role')=='Titular']
 if title and any(not same_person(client,p) or booking_person_conflict(client,p) for p in title):return False
 matches=[p for p in people if crm_norm(p.get('Nome'))==crm_norm(client.get('Nome'))]
 if any(booking_person_conflict(client,p) for p in matches):return False
 if people and not matches:return False
 if not explicit and (not ref or newref!=ref or not matches):return False
 if explicit and not (matches or (ref and newref==ref)):return False
 # Do not use a different booking period on a purportedly identical voucher.
 for key,label in (('ida','Ida'),('volta','Volta')):
  old=passenger_date(original.get(label));new=passenger_date(parsed.get(key))
  if old and new and old!=new and not (ref and ref==newref):return False
 return True

def historical_merge_people(previous, incoming):
 """Same-name document disagreements are review cases, not extra passengers."""
 result=[dict(p) for p in previous if isinstance(p,dict) and p.get('Nome')]
 conflict=False
 for person in incoming:
  if not isinstance(person,dict) or not person.get('Nome'):continue
  same=[p for p in result if crm_norm(p.get('Nome'))==crm_norm(person.get('Nome')) or shared_document(p,person)]
  if len(same)>1 or any(booking_person_conflict(p,person) or crm_norm(p.get('Nome'))!=crm_norm(person.get('Nome')) for p in same):
   conflict=True;continue
  if same:
   for k,v in person.items():
    if v and not same[0].get(k):same[0][k]=v
  else:result.append(dict(person))
 return result,conflict

def historical_merge_services(old,new):
 # Preserve corrected dates/times and names if the same uniquely identified
 # item was read differently by the new parser. Distinct visits remain distinct.
 result=merge_services([],old)
 incoming=merge_services([],new)
 def identity(a,b):
  ra=historical_ref(a.get('localizador'));rb=historical_ref(b.get('localizador'))
  na=crm_norm(a['nome']);nb=crm_norm(b['nome'])
  return ((na==nb or (ra and ra==rb and (na.startswith(nb+' ') or nb.startswith(na+' ')))) and not(ra and rb and ra!=rb) and not(a.get('data') and b.get('data') and a['data']!=b['data']))
 for x in incoming:
  matches=[p for p in result if identity(p,x)]
  repeated=sum(1 for p in incoming if identity(p,x))>1
  if len(matches)==1 and not repeated:
   p=matches[0]
   for k,v in x.items():
    if v and not p.get(k):p[k]=v
   if p.get('categoria')=='Serviço adicional' and x.get('categoria'):p['categoria']=x['categoria']
  else:result=merge_services(result,[x])
 return result

HISTORIC_DETAIL_KEYS=('ref','dest','ida','volta','operadora','hotel','hloc','aloc','quarto','regime','hotel_address','checkin','checkout','checkin_date','checkin_time','checkout_date','checkout_time','cancelamento','protection','source_text')
def historical_detail_merge(old,new,fields,kind):
 def identity(a,b):
  # Ref alone isn't sufficient: one PNR can cover many air legs; one hotel
  # code can cover several rooms. Dates/routes distinguish real repeats.
  def same(k):return bool(a.get(k) and b.get(k) and historical_ref(a[k])==historical_ref(b[k]))
  def compatible(keys):return all(not a.get(k) or not b.get(k) or historical_ref(a[k])==historical_ref(b[k]) for k in keys)
  if kind=='hotel':
   return (same('localizador') or same('nome')) and compatible(('checkin_date','checkout_date','quarto','localizador'))
  return (same('numero') or (same('origem') and same('destino') and same('saida_hora'))) and compatible(('saida_data','origem','destino'))
 result=detail_merge([],old,fields,kind);warning=False
 for x in detail_merge([],new,fields,kind):
  matches=[p for p in result if identity(p,x)]
  if len(matches)==1:
   row=matches[0]
   for k,v in x.items():
    if v and not row.get(k):row[k]=v
    elif v and k!='observacoes' and historical_ref(row.get(k))!=historical_ref(v):warning=True
   if x.get('observacoes') and x['observacoes'] not in row.get('observacoes',''):
    row['observacoes']=(row.get('observacoes','')+'\n'+x['observacoes']).strip()[:5000]
  elif len(matches)>1:warning=True
  elif x not in result:result.append(x)
 return result[:100],warning

def historical_merge_booking(base,read):
 base=remove_legacy_auto_cards(base,read)
 out=dict(base)
 for k in HISTORIC_DETAIL_KEYS:
  if read.get(k) and not out.get(k):out[k]=read[k]
 out['services']=historical_merge_services(out.get('services',[]),read.get('services',[]))
 out['flights']=list(dict.fromkeys([str(x) for x in (out.get('flights') or [])+(read.get('flights') or []) if x]))[:100]
 out['hotel_details'],hw=historical_detail_merge(out.get('hotel_details',[]),read.get('hotel_details',[]),HOTEL_DETAIL_FIELDS,'hotel')
 out['flight_details'],fw=historical_detail_merge(out.get('flight_details',[]),read.get('flight_details',[]),FLIGHT_DETAIL_FIELDS,'flight')
 for key in ('source_pages','voucher_notes','voucher_detail_warning','voucher_reader_format'):
  if read.get(key) and not out.get(key):out[key]=read[key]
 if read.get('source_pages') and len(read['source_pages'])>len(out.get('source_pages') or []) and ' '.join((read.get('source_text') or '').split())==' '.join((out.get('source_text') or '').split()):out['source_pages']=read['source_pages']
 out['people'],conflict=historical_merge_people(out.get('people',[]),read.get('people',[]))
 conflict|=hw or fw
 for k in ('checkin','checkout'):
  if not out.get(k):out[k]=' '.join(str(out.get(k+'_'+s) or '') for s in ('date','time')).strip()
 return out,conflict

def historical_prepare(original,client,reads,post_details=()):
 b=existing_booking_view(original)
 # Keep titular first and use the customer profile as the authoritative one.
 titular=passenger_profile(client)
 if not titular.get('Nome'):raise ValueError('Cliente sem nome.')
 b['people'],conflict=historical_merge_people([titular],b.get('people',[]))
 legacy_deps=original.get('Dependentes vinculados',[])
 if isinstance(legacy_deps,list):
  b['people'],warning=historical_merge_people(b['people'],legacy_deps);conflict|=warning
 elif legacy_deps:conflict=True
 for post in post_details:
  b,warning=historical_merge_booking(b,existing_booking_view(post));conflict|=warning
 # A retained extraction can be useful even when the original PDF is missing.
 if b.get('source_text') or b.get('source_pages'):
  try:
   # Re-read the archived content, without seeding the old booking ID.
   parsed=historical_read_source(b)
   if parsed and historical_document_matches(parsed,original,client,True):
    b,w=historical_merge_booking(b,parsed);conflict|=w
   elif not reads:conflict=True
  except Exception:
   if not reads:conflict=True
 for parsed in reads:
  if historical_document_matches(parsed,original,client,True):
   b,w=historical_merge_booking(b,parsed);conflict|=w
  else:conflict=True
 # Keep the true customer first, with old manually assigned documents intact.
 people=b.get('people',[])
 if not people or not same_person(client,people[0]):raise ValueError('Titular incompatível.')
 updated=dict(original)
 updated['Detalhes da reserva']=b
 updated['Dependentes vinculados']=people[1:]
 if people and (not original.get('Passageiros') or crm_norm(original.get('Passageiros'))==crm_norm(titular.get('Nome'))):
  updated['Passageiros']=', '.join(p['Nome'] for p in people)
 # Populate only empty legacy fields; never change sale amount/status or dates
 # already stored, nor seller/client ownership or manual notes.
 for label,key in (('Localizador','ref'),('Destino','dest'),('Ida','ida'),('Volta','volta'),*RESERVATION_DETAIL_FIELDS.items()):
  if not updated.get(label) and b.get(key):updated[label]=b[key]
 cust=dict(client)
 for k,v in passenger_profile(people[0]).items():
  if k!='Nome' and v and not cust.get(k):cust[k]=v
 deps=client.get('Dependentes vinculados',[])
 if not isinstance(deps,list):deps=[];conflict=True
 else:
  combined,w=historical_merge_people([passenger_profile(cust)]+deps,[passenger_profile(p) for p in people[1:]])
  conflict|=w;cust['Dependentes vinculados']=combined[1:]
 return updated,cust,conflict

def historic_refresh_candidates(c,rid):
 row=c.execute("SELECT id,owner,data FROM records WHERE id=%s AND module='Reservas'",(rid,)).fetchone()
 if not row:return None
 owner=row['owner'];original=json.loads(row['data'])
 clients={r['id']:r for r in c.execute("SELECT id,owner,data FROM records WHERE module='Clientes' AND owner=%s",(owner,))}
 cid=linked_client(original,owner,clients)
 if not cid:return row,None,[],[]
 cust=clients[cid]
 posts=[]
 ref=historical_ref(original.get('Localizador'))
 for p in c.execute("SELECT id,owner,data FROM records WHERE module='Pós-venda' AND owner=%s",(owner,)):
  d=json.loads(p['data']);prid=crm_record_id(d.get('ID reserva CRM'))
  if linked_client(d,owner,clients)!=cid:continue
  if prid==rid or (not prid and ref and historical_ref(d.get('Localizador'))==ref):
   posts.append(p)
 # If another reservation of this client has the same locator, don't use
 # legacy unpinned posts or unpinned attachments.
 same_ref=False
 if ref:
  for p in c.execute("SELECT id,owner,data FROM records WHERE module='Reservas' AND owner=%s AND id<>%s",(owner,rid)):
   d=json.loads(p['data'])
   if historical_ref(d.get('Localizador'))==ref:same_ref=True;break
 if same_ref:posts=[p for p in posts if crm_record_id(json.loads(p['data']).get('ID reserva CRM'))==rid]
 post_ids={p['id'] for p in posts};docs=[]
 for a in c.execute("SELECT id,owner,data::jsonb - 'content' AS meta FROM records WHERE module='PDF pós-venda' AND owner=%s",(owner,)):
  m=a['meta'];aid=crm_record_id(m.get('client'));arid=crm_record_id(m.get('reservation'));parent=crm_record_id(m.get('parent'))
  if aid and aid!=cid:continue
  if arid and arid!=rid:continue
  if parent and parent not in post_ids and not arid:continue
  explicit=arid==rid or parent in post_ids
  if not explicit and (aid!=cid or same_ref or not ref):continue
  ext=os.path.splitext(str(m.get('name') or '').lower())[1]
  if ext not in BOOKING_READ_EXTENSIONS:continue
  if not explicit and ext not in BOOKING_AUTO_EXTENSIONS:continue
  docs.append((a,explicit))
 return row,cust,posts,docs

def historic_refresh_one(rid):
 with db() as c:
  if c.execute("SELECT 1 FROM crm_voucher_refresh WHERE reservation=%s AND version=%s",(rid,HISTORIC_VOUCHER_VERSION)).fetchone():return
  context=historic_refresh_candidates(c,rid)
 if not context:return
 row,cust,posts,docs=context
 if not cust:
  with db() as c:voucher_refresh_status(c,rid,'revisar','Vínculo com o titular não identificado; nenhum dado alterado.')
  return
 original=json.loads(row['data']);client=json.loads(cust['data']);reads=[];failed=False;used=[];file_failures=[]
 for a,explicit in docs:
  try:
   with db() as c:current=c.execute("SELECT owner,data FROM records WHERE id=%s AND module='PDF pós-venda'",(a['id'],)).fetchone()
   if not current or current['owner']!=row['owner']:
    if explicit:failed=True;file_failures.append((a,'Arquivo não localizado ou alterado.'))
    continue
   meta=json.loads(current['data']);check=dict(meta);check.pop('content',None)
   if check!=a['meta']:
    if explicit:failed=True;file_failures.append((a,'Arquivo alterado durante a leitura.'))
    continue
   raw=base64.b64decode(meta.get('content',''),validate=True)
   if len(raw)>5*1024*1024:
    if explicit:failed=True;file_failures.append((a,'Arquivo acima do limite de leitura de 5 MB.'))
    continue
   # Give the interactive reader precedence instead of starting another
   # old PDF while a seller's review is waiting.
   while True:
    with _funnel_job_lock:waiting=bool(_funnel_job_ids)
    if not waiting:break
    time.sleep(.25)
   parsed=extract_booking(raw,str(meta.get('name') or 'reserva.pdf'),allow_ocr=False)
   if historical_document_matches(parsed,original,client,explicit):
    reads.append(parsed);used.append(a)
   elif explicit:failed=True;file_failures.append((a,'Não foi possível confirmar titular/localizador do voucher.'))
  except Exception:
   if explicit:failed=True;file_failures.append((a,'Arquivo não legível automaticamente; confira ou importe manualmente.'))
 with db() as c:
  c.execute('LOCK TABLE records IN SHARE ROW EXCLUSIVE MODE')
  if c.execute("SELECT 1 FROM crm_voucher_refresh WHERE reservation=%s AND version=%s",(rid,HISTORIC_VOUCHER_VERSION)).fetchone():return
  now=historic_refresh_candidates(c,rid)
  if not now or not now[1] or now[0]!=row or now[1]['id']!=cust['id'] or now[1]['owner']!=cust['owner']:
   voucher_refresh_status(c,rid,'revisar','Cadastro alterado durante a leitura. Execute novamente.');return
  available={a['id']:a for a,_ in now[3]}
  if any(available.get(a['id'])!=a for a in used):
   voucher_refresh_status(c,rid,'revisar','Documento alterado durante a leitura. Execute novamente.');return
  latest=json.loads(now[1]['data']);post_details=[json.loads(p['data']) for p in now[2]]
  updated,cust_data,conflict=historical_prepare(original,latest,reads,post_details)
  updated['ID cliente CRM']=str(cust['id'])
  changed=(updated!=original or cust_data!=latest)
  if updated!=original:update_record(c,rid,updated)
  if cust_data!=latest:update_record(c,cust['id'],cust_data)
  for p in now[2]:
   before=json.loads(p['data']);after=dict(before);b=existing_booking_view(before)
   b,w=historical_merge_booking(b,updated['Detalhes da reserva']);conflict|=w
   # The reservation is authoritative for the passenger ordering; keep any
   # extra fields from the linked post-sale record that aren't in the reservation.
   b['people'],w=historical_merge_people(updated['Detalhes da reserva']['people'],b.get('people',[]));conflict|=w
   after['Detalhes da reserva']=b;after['ID reserva CRM']=str(rid);after['ID cliente CRM']=str(cust['id'])
   after['Dependentes vinculados']=b['people'][1:]
   if not after.get('Passageiros'):after['Passageiros']=', '.join(x['Nome'] for x in b['people'])
   for label,key in (('Localizador','ref'),('Destino','dest'),('Ida','ida'),('Volta','volta'),*RESERVATION_DETAIL_FIELDS.items()):
    if not after.get(label) and b.get(key):after[label]=b[key]
   if after!=before:update_record(c,p['id'],after);changed=True
  for a in used:
   if historical_pin_attachment(c,a,rid,cust['id'],row['owner'],str(updated.get('Localizador') or '')):
    historic_file_status(c,a['id'],rid,'integrado','Voucher lido e vinculado à reserva existente.')
   else:
    failed=True;historic_file_status(c,a['id'],rid,'revisar','Vínculo do arquivo precisa de conferência.')
  for a,message in file_failures:
   if a['id'] in available:historic_file_status(c,a['id'],rid,'revisar',message)
  had_source=bool(reads or updated['Detalhes da reserva'].get('source_text') or updated['Detalhes da reserva'].get('source_pages'))
  status='revisar' if failed or conflict else 'atualizada' if had_source and changed else 'conferida' if had_source else 'sem_voucher'
  detail='Um ou mais dados/documentos precisam de conferência; informações existentes preservadas.' if status=='revisar' else 'Sem voucher legível vinculado; informações existentes preservadas.' if status=='sem_voucher' else 'Configuração atual aplicada sem alterar valores de venda.'
  voucher_refresh_status(c,rid,status,detail)

def historic_voucher_worker():
 try:
  with db() as c:
   voucher_refresh_table(c)
   ids=[r['id'] for r in c.execute("""SELECT r.id FROM records r LEFT JOIN crm_voucher_refresh j
   ON j.reservation=r.id AND j.version=%s WHERE r.module='Reservas' AND j.reservation IS NULL ORDER BY r.id""",(HISTORIC_VOUCHER_VERSION,))]
  for rid in ids:
   try:historic_refresh_one(rid)
   except Exception as exc:
    app.logger.warning('Atualização de reserva antiga: %s',type(exc).__name__)
    with db() as c:voucher_refresh_status(c,rid,'revisar','Não foi possível concluir a leitura; nenhum dado parcial gravado.')
 except Exception as exc:
  app.logger.warning('Atualização de vouchers interrompida: %s',type(exc).__name__)

def historic_coverage(c):
 """Map coverage of ALL signed-in agency customers and attachments,
 including profiles with no sale, unlinked post-sale and unmatched files."""
 from collections import defaultdict,Counter
 rows=c.execute("SELECT id,module,owner,data FROM records WHERE module IN ('Clientes','Reservas','Pós-venda')").fetchall()
 clients={r['id']:r for r in rows if r['module']=='Clientes'}
 reserves={r['id']:r for r in rows if r['module']=='Reservas'}
 posts={r['id']:r for r in rows if r['module']=='Pós-venda'}
 linked=defaultdict(list);post_links={}
 js={r['reservation']:r['status'] for r in c.execute("SELECT reservation,status FROM crm_voucher_refresh WHERE version=%s",(HISTORIC_VOUCHER_VERSION,))}
 for rid,r in reserves.items():
  d=json.loads(r['data']);cid=linked_client(d,r['owner'],clients)
  if cid:linked[cid].append(rid)
 for pid,r in posts.items():
  d=json.loads(r['data']);cid=linked_client(d,r['owner'],clients);rid=crm_record_id(d.get('ID reserva CRM'))
  matches=[i for i in linked.get(cid,[]) if i==rid] if rid else [i for i in linked.get(cid,[]) if historical_ref(d.get('Localizador')) and historical_ref(d.get('Localizador'))==historical_ref(json.loads(reserves[i]['data']).get('Localizador'))]
  if len(matches)==1:post_links[pid]=matches[0]
 file_status={r['attachment']:r for r in c.execute("SELECT attachment,reservation,status,detail FROM crm_voucher_refresh_files WHERE version=%s",(HISTORIC_VOUCHER_VERSION,))}
 docs=[];client_docs=defaultdict(list)
 for a in c.execute("SELECT id,owner,data::jsonb - 'content' AS meta FROM records WHERE module='PDF pós-venda' ORDER BY id DESC"):
  m=a['meta'];ext=os.path.splitext(str(m.get('name') or '').lower())[1]
  rid=crm_record_id(m.get('reservation'));parent=crm_record_id(m.get('parent'));cid=crm_record_id(m.get('client'))
  if not rid and parent:rid=post_links.get(parent)
  if not cid and rid and rid in reserves and reserves[rid]['owner']==a['owner']:cid=linked_client(json.loads(reserves[rid]['data']),a['owner'],clients)
  if cid and (cid not in clients or clients[cid]['owner']!=a['owner']):cid=None
  saved=file_status.get(a['id'])
  if saved:
   status=saved['status'];detail=saved['detail']
  elif ext not in BOOKING_READ_EXTENSIONS:status='outro';detail='Arquivo preservado; formato não destinado à leitura de voucher.'
  elif rid and js.get(rid) not in ('atualizada','conferida','revisar','sem_voucher'):status='pendente';detail='Aguardando verificação do vínculo.'
  elif not rid and cid and any(i not in js for i in linked.get(cid,[])):status='pendente';detail='Aguardando verificação das reservas do titular.'
  else:status='revisar';detail='Não foi possível confirmar este arquivo como voucher de uma reserva existente. Original preservado.'
  item=dict(id=a['id'],name=m.get('name') or 'Arquivo',cid=cid,rid=rid,status=status,detail=detail)
  docs.append(item)
  if cid:client_docs[cid].append(status)
 client_items=[]
 for cid,r in clients.items():
  states=[js.get(i,'pendente') for i in linked.get(cid,[])]
  file_states=client_docs.get(cid,[])
  if 'pendente' in states or 'pendente' in file_states:status='pendente'
  elif any(x in ('revisar','sem_voucher') for x in states) or 'revisar' in file_states:status='revisar'
  elif states:status='conferido'
  else:status='sem_reserva'
  client_items.append(dict(id=cid,name=json.loads(r['data']).get('Nome') or 'Cliente sem nome',status=status,reservas=len(states)))
 return dict(client_items=client_items,client_counts=Counter(x['status'] for x in client_items),docs=docs,doc_counts=Counter(x['status'] for x in docs),posts_total=len(posts),posts_unlinked=len(posts)-len(post_links))

def start_historic_voucher_refresh():
 global _refresh_thread
 with _refresh_thread_lock:
  if _refresh_thread and _refresh_thread.is_alive():return
  _refresh_thread=threading.Thread(target=historic_voucher_worker,name='historic-voucher-refresh',daemon=True)
  _refresh_thread.start()

@app.route('/atualizar-cadastros',methods=['GET','POST'])
def historic_voucher_page():
 if session.get('role')!='admin':abort(403)
 if request.method=='POST':
  if _refresh_thread and _refresh_thread.is_alive():return redirect(url_for('historic_voucher_page'))
  with db() as c:
   voucher_refresh_table(c)
   if request.form.get('scope')=='all':
    c.execute("DELETE FROM crm_voucher_refresh WHERE version=%s",(HISTORIC_VOUCHER_VERSION,))
    c.execute("DELETE FROM crm_voucher_refresh_files WHERE version=%s",(HISTORIC_VOUCHER_VERSION,))
   else:
    c.execute("DELETE FROM crm_voucher_refresh WHERE version=%s AND status IN ('revisar','sem_voucher')",(HISTORIC_VOUCHER_VERSION,))
    c.execute("DELETE FROM crm_voucher_refresh_files WHERE version=%s AND status<>'integrado'",(HISTORIC_VOUCHER_VERSION,))
  start_historic_voucher_refresh()
  return redirect(url_for('historic_voucher_page'))
 # Restart interrupted work; completed reservations are never processed twice.
 start_historic_voucher_refresh()
 with db() as c:
  voucher_refresh_table(c)
  items=c.execute("""SELECT r.id,r.data::jsonb->>'Cliente' AS cliente,r.data::jsonb->>'Localizador' AS ref,
    COALESCE(j.status,'pendente') AS status, j.detail FROM records r LEFT JOIN crm_voucher_refresh j
    ON j.reservation=r.id AND j.version=%s WHERE r.module='Reservas' ORDER BY r.id DESC""",(HISTORIC_VOUCHER_VERSION,)).fetchall()
  cover=historic_coverage(c)
  total_clients=len(cover['client_items'])
 counts={k:sum(x['status']==k for x in items) for k in ('atualizada','conferida','sem_voucher','revisar','pendente')}
 return page("""<section class="modulehero"><div><h2>Atualização dos cadastros</h2><p>Leitura dos vouchers existentes e sincronização de Clientes, Reservas e Pós-venda.</p></div></section>
 <div class="grid"><article><small>Clientes na base</small><h2>{{total_clients}}</h2></article><article><small>Reservas na base</small><h2>{{items|length}}</h2></article><article><small>Atualizadas / conferidas</small><h2>{{counts.atualizada + counts.conferida}}</h2></article><article><small>Sem voucher legível</small><h2>{{counts.sem_voucher}}</h2></article><article><small>Requer conferência</small><h2>{{counts.revisar}}</h2></article><article><small>Pendentes</small><h2>{{counts.pendente}}</h2></article></div>
 <article><h3>Atualização geral • leitor adaptativo</h3><p>O sistema relê os vouchers existentes, completa campos vazios de titulares e acompanhantes, atualiza hospedagens, voos e serviços e sincroniza as fichas. O voucher resumido é gerado a partir dos dados atualizados. Dados manuais, valores, responsáveis e documentos originais são preservados; nenhuma nova venda é criada.</p>{% if counts.pendente %}<p class="cg-note">Processamento em andamento. Esta tela atualiza a cada 15 segundos.</p><script>setTimeout(()=>location.reload(),15000)</script>{% else %}<p class="cg-note">Todas as reservas foram verificadas nesta etapa; consulte as pendências abaixo.</p><form method="post" style="display:flex;gap:10px;flex-wrap:wrap"><input type="hidden" name="csrf" value="{{session.csrf}}"><button name="scope" value="pending">Reprocessar pendências</button><button name="scope" value="all" onclick="return confirm('Reler todos os vouchers novamente sem alterar informações manuais?')">Atualizar todos novamente</button></form>{% endif %}</article>
 <h3>Cobertura de toda a base</h3><div class="grid"><article><small>Clientes conferidos</small><h2>{{cover.client_counts.conferido}}</h2></article><article><small>Clientes sem reserva vinculada</small><h2>{{cover.client_counts.sem_reserva}}</h2></article><article><small>Clientes a conferir</small><h2>{{cover.client_counts.revisar}}</h2></article><article><small>Arquivos existentes</small><h2>{{cover.docs|length}}</h2></article><article><small>Vouchers lidos e integrados</small><h2>{{cover.doc_counts.integrado}}</h2></article><article><small>Arquivos para revisão</small><h2>{{cover.doc_counts.revisar}}</h2></article><article><small>Fichas de pós-venda</small><h2>{{cover.posts_total}}</h2><p>{{cover.posts_unlinked}} sem reserva confirmada</p></article></div>
 <details class="cg-subcard"><summary>Todos os clientes ({{cover.client_items|length}})</summary><div class="cg-grid">{% for x in cover.client_items %}<article class="cg-card"><h4>{{x.name}}</h4><p>{{x.reservas}} reserva(s) • {{client_labels[x.status]}}</p><a class="cg-outline" href="{{url_for('home',m='Clientes',client=x.id)}}">Abrir cliente</a></article>{% endfor %}</div></details>
 <details class="cg-subcard" {% if cover.doc_counts.revisar %}open{% endif %}><summary>Arquivos e vouchers ({{cover.docs|length}})</summary><div class="cg-grid">{% for x in cover.docs %}<article class="cg-card"><h4>{{x.name}}</h4><p>{{doc_labels[x.status]}}</p><small>{{x.detail}}</small>{% if x.cid %}<p><a class="cg-outline" href="{{url_for('home',m='Clientes',client=x.cid,section='documentos')}}">Abrir documentos do cliente</a></p>{% endif %}</article>{% endfor %}</div></details>
 <h3>Reservas existentes</h3>
 <div class="cg-grid">{% for x in items %}<article class="cg-card"><h3>{{x.cliente or 'Titular a conferir'}}</h3><small>{{x.ref or 'Sem localizador'}}</small><p><b>{{labels[x.status]}}</b></p><p>{{x.detail or 'Aguardando leitura'}}</p><a class="cg-outline" href="{{url_for('home',m='Reservas',record=x.id)}}">Abrir reserva</a> <a class="cg-primary" href="{{url_for('voucher_summary',i=x.id)}}" target="_blank" rel="noopener">Voucher resumido</a></article>{% endfor %}</div>""",items=items,counts=counts,total_clients=total_clients,cover=cover,client_labels={'conferido':'Conferido','revisar':'Conferir','sem_reserva':'Sem reserva vinculada','pendente':'Pendente'},doc_labels={'integrado':'Integrado','revisar':'Conferir','outro':'Outro arquivo','pendente':'Pendente'},labels={'atualizada':'Atualizada','conferida':'Conferida','sem_voucher':'Sem voucher legível','revisar':'Conferir','pendente':'Pendente'})


run_existing_sales_migration()
start_historic_voucher_refresh()

if __name__=='__main__':
 from waitress import serve
 serve(app,host='0.0.0.0',port=int(os.environ.get('PORT','8080')),threads=4)
