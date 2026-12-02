from pathlib import Path
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from PIL import Image, ImageDraw, ImageFont
import hashlib, re, math

ROOT=Path.cwd()
TMP=Path(r'C:\Users\sreeh\AppData\Local\Temp\cspec_report_template')
TEMPLATE=Path(r'C:\Users\sreeh\Downloads\Template - Report - CSE-AIE (1).docx')
OUT=ROOT/'C-Spec_Project_Report_Team_3.docx'
assert hashlib.sha256(TEMPLATE.read_bytes()).hexdigest().upper()=='66C32A6236147E56C6E27956C8F9AD96EAC7067C9E012FF1607F7C8ABE92F53A'

# Build a readable vector-like architecture figure using Pillow.
arch=TMP/'architecture.png'
im=Image.new('RGB',(1500,800),'white'); draw=ImageDraw.Draw(im)
try:
    title=ImageFont.truetype('arial.ttf',32); font=ImageFont.truetype('arial.ttf',23); small=ImageFont.truetype('arial.ttf',19)
except Exception: title=font=small=ImageFont.load_default()
draw.text((45,25),'C-Spec hybrid inference and scheduling architecture',fill='#102744',font=title)
boxes=[(50,140,390,280,'Dashboard','Streamlit / Minikube','#e8f1fb'),(565,140,960,280,'Coordinator API','FastAPI / EC2 K3s','#dcecff'),(1130,140,1450,280,'Persistent state','SQLite / EBS volume','#f0f3f7'),(55,475,450,645,'Kaggle CPU workers','Notebook sessions / inference','#e9f6ed'),(550,475,965,645,'Laptop workers','Ollama / RTX 4060 / GTX 1650 Ti / HP','#e9f6ed'),(1080,475,1450,645,'Worker protocol','Heartbeat / claim / result','#f6f1e5')]
for x1,y1,x2,y2,a,b,c in boxes:
    draw.rounded_rectangle((x1,y1,x2,y2),radius=18,fill=c,outline='#344b66',width=3)
    draw.text((x1+18,y1+28),a,fill='#102744',font=font); draw.multiline_text((x1+18,y1+78),b,fill='#263746',font=small,spacing=6)
def arrow(a,b):
    draw.line((a,b),fill='#344b66',width=5); ang=math.atan2(b[1]-a[1],b[0]-a[0]); p=[b,(b[0]-18*math.cos(ang-.5),b[1]-18*math.sin(ang-.5)),(b[0]-18*math.cos(ang+.5),b[1]-18*math.sin(ang+.5))]; draw.polygon(p,fill='#344b66')
arrow((390,210),(565,210)); arrow((960,210),(1130,210)); arrow((760,280),(760,475)); arrow((250,475),(250,280)); arrow((760,475),(760,280)); arrow((1260,475),(960,280))
draw.text((54,730),'Remote workers connect outbound over HTTPS; the coordinator is a single-node deployment in the demonstrated setup.',fill='#344b66',font=small)
im.save(arch)

doc=Document(str(TEMPLATE)); original=list(doc.paragraphs)
def set_text(p,text):
    if p.runs:
        p.runs[0].text=text
        for r in p.runs[1:]: r._element.getparent().remove(r._element)
    else: p.add_run(text)
set_text(original[0],'C-SPEC: HETEROGENEOUS LLM SCHEDULER')
set_text(original[2],'Submitted by Team 3')
set_text(original[3],'BL.SC.U4AIE24049\t\tSreehari Sathyajith')
set_text(original[4],'BL.SC.U4AIE24043\t\tRohan U')
set_text(original[5],'BL.SC.U4AIE24051\t\tSwarna Sri Ashwika')
breaks=[p for p in original if p._p.pPr is not None and p._p.pPr.sectPr is not None]
assert len(breaks)==4
for p in original[17:]:
    if p not in breaks: p._element.getparent().remove(p._element)

# Use the template's page layout and section breaks; harmonize its report text styles.
styles=doc.styles; normal=styles['Normal']; normal.font.name='Times New Roman'; normal.font.size=Pt(12); normal._element.rPr.rFonts.set(qn('w:eastAsia'),'Times New Roman')
normal.paragraph_format.alignment=WD_ALIGN_PARAGRAPH.JUSTIFY; normal.paragraph_format.line_spacing=1.5; normal.paragraph_format.space_after=Pt(6); normal.paragraph_format.first_line_indent=Inches(.28)
for name,size in [('Heading 1',16),('Heading 2',14),('Heading 3',12)]:
    if name not in [s.name for s in styles]: st=styles.add_style(name,WD_STYLE_TYPE.PARAGRAPH)
    else: st=styles[name]
    st.font.name='Times New Roman'; st.font.size=Pt(size); st.font.bold=True; st.font.color.rgb=RGBColor(16,39,68); st._element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'),'Times New Roman'); st.paragraph_format.keep_with_next=True; st.paragraph_format.first_line_indent=Inches(0); st.paragraph_format.space_before=Pt(12); st.paragraph_format.space_after=Pt(6)
styles['Heading 1'].paragraph_format.alignment=WD_ALIGN_PARAGRAPH.CENTER
if 'Code Listing' not in styles: cs=styles.add_style('Code Listing',WD_STYLE_TYPE.PARAGRAPH)
else: cs=styles['Code Listing']
cs.font.name='Consolas'; cs.font.size=Pt(7.5); cs._element.rPr.rFonts.set(qn('w:eastAsia'),'Consolas'); cs.paragraph_format.line_spacing=1; cs.paragraph_format.space_after=Pt(0); cs.paragraph_format.first_line_indent=Inches(0)
hdr=doc.sections[4].header.paragraphs[0]; hdr.clear(); hdr.add_run('C-SPEC  |  CHAPTER ').font.size=Pt(9)
fld=OxmlElement('w:fldSimple'); fld.set(qn('w:instr'),'STYLEREF "Heading 1"'); hdr._p.append(fld)

def ptext(text='',style=None,before=None,align=None,italic=False):
    p=doc.add_paragraph(style=style or 'Normal')
    if before is not None: before._p.addprevious(p._p)
    r=p.add_run(text); r.italic=italic
    if align is not None: p.alignment=align
    return p
def h(text,level=1,before=None): return ptext(text,'Heading '+str(level),before)
def tbl(headers,rows,before,widths=None):
    t=doc.add_table(rows=1,cols=len(headers)); t.autofit=False
    borders=OxmlElement('w:tblBorders')
    for edge in ('top','left','bottom','right','insideH','insideV'):
        el=OxmlElement('w:'+edge); el.set(qn('w:val'),'single'); el.set(qn('w:sz'),'5'); el.set(qn('w:color'),'D9D9D9'); borders.append(el)
    t._tbl.tblPr.append(borders)
    if widths:
        for col,w in zip(t.columns,widths): col.width=Inches(w)
    for j,v in enumerate(headers):
        c=t.rows[0].cells[j]; c.text=str(v); c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
        sh=OxmlElement('w:shd'); sh.set(qn('w:fill'),'163252'); c._tc.get_or_add_tcPr().append(sh)
        for r in c.paragraphs[0].runs: r.font.name='Times New Roman'; r.font.size=Pt(9); r.font.bold=True; r.font.color.rgb=RGBColor(255,255,255)
    for i,row in enumerate(rows):
        cells=t.add_row().cells
        if widths:
            for c,w in zip(cells,widths): c.width=Inches(w)
        for j,v in enumerate(row):
            c=cells[j]; c.text=str(v); c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
            if i%2:
                sh=OxmlElement('w:shd'); sh.set(qn('w:fill'),'EEF3F8'); c._tc.get_or_add_tcPr().append(sh)
            for pp in c.paragraphs:
                pp.paragraph_format.first_line_indent=Inches(0); pp.paragraph_format.line_spacing=1
                for r in pp.runs: r.font.name='Times New Roman'; r.font.size=Pt(8.5)
    before._p.addprevious(t._tbl); return t
def fig(path,caption,before,width=5.35):
    cap=ptext(caption,before=before,align=WD_ALIGN_PARAGRAPH.CENTER,italic=True); cap.paragraph_format.first_line_indent=Inches(0); cap.paragraph_format.keep_with_next=True
    for r in cap.runs: r.font.size=Pt(10)
    pic=doc.add_paragraph(); before._p.addprevious(pic._p); pic.alignment=WD_ALIGN_PARAGRAPH.CENTER; pic.paragraph_format.first_line_indent=Inches(0); pic.add_run().add_picture(str(path),width=Inches(width))
def word_field(p,code):
    for typ,val in [('begin',None),('instrText',code),('separate',None),('text','Update this field in Word.'),('end',None)]:
        r=OxmlElement('w:r')
        if typ in ('begin','separate','end'):
            x=OxmlElement('w:fldChar'); x.set(qn('w:fldCharType'),typ); r.append(x)
        elif typ=='instrText':
            x=OxmlElement('w:instrText'); x.set(qn('xml:space'),'preserve'); x.text=val; r.append(x)
        else: x=OxmlElement('w:t'); x.text=val; r.append(x)
        p._p.append(r)
def chapter(title,subs):
    if title: h(title)
    for name,paras in subs:
        h(name,2)
        for text in paras: ptext(text)

# Front matter.
b=breaks[0]; h('ACKNOWLEDGEMENTS',before=b)
for text in [
'We, the members of Team 3, express our sincere gratitude to our project guide, Dr. Beena B.M., and to the faculty and staff of the Department of Computer Science and Engineering at Amrita School of Computing, Bengaluru, for their guidance and academic support.',
'We thank the institution and course faculty for the opportunity to study cloud computing through a practical distributed-systems project. We also acknowledge AWS EC2, Kubernetes, Kaggle notebooks, Docker, Ollama, and Tailscale as elements of the prototype environment.',
'We are grateful to everyone who contributed time and equipment to the demonstration, including the owners of participating laptop worker nodes. The results are limited to observations recorded in the dashboard and logs; they are prototype evidence, not production service commitments.',
'Finally, we thank our families and peers for their encouragement during the design, implementation, and documentation of C-Spec.']: ptext(text,before=b)
b=breaks[1]; h('ABSTRACT',before=b)
ptext('C-Spec is a prototype scheduler for language-model inference across independently operated workers. A FastAPI coordinator on an AWS EC2 virtual machine under K3s accepts requests, records job state and measurements in SQLite, and assigns work to Kaggle CPU notebook sessions and laptop-based Ollama containers. A Streamlit dashboard exposes round robin, least outstanding, fixed-delay hedging, and adaptive conformal scheduling, with manual prompts and automated traffic from 100 presets. The adaptive policy predicts attempt time per worker using a cold-start fallback, a history-based median adjustment, and a ridge-linear model after sufficient observations. It adds an empirical nonnegative-residual quantile to form an upper estimate and uses that estimate, an operator target, worker reachability, and a rolling duplicate-work budget to decide whether to launch a delayed backup. A dashboard snapshot showed 118 requests, a 3% hedge rate, P50 TTFT of 1,774 ms, P95 TTFT of 8,140 ms, and 100% observed upper-bound coverage across 10 adaptive attempts. These are small, uncontrolled descriptive samples, not an SLA or causal improvement. The deployment demonstrates orchestration across unlike workers, but its single EC2/K3s coordinator and SQLite-backed replica do not provide business-grade redundancy. AWS cost is described from resource configuration and a calculation method because no bill was supplied. C-Spec is an educational integration prototype, not a first-of-kind scheduler.',before=b)
b=breaks[2]; h('TABLE OF CONTENTS',before=b); ptext('Update this Word field to populate final page numbers.',before=b,italic=True); x=ptext('',before=b); x.paragraph_format.first_line_indent=Inches(0); word_field(x,'TOC \\o "1-3" \\h \\z \\u')
b=breaks[3]; h('LIST OF FIGURES',before=b); x=ptext('',before=b); word_field(x,'TOC \\h \\z \\c "Figure"'); h('LIST OF TABLES',before=b); x=ptext('',before=b); word_field(x,'TOC \\h \\z \\c "Table"')

chapter('CHAPTER 1 — INTRODUCTION',[
('1.1 Background',[
'Large language models can answer many prompts, but serving them requires compute that may not be available on one machine. An educational pool may combine a small cloud virtual machine for control, temporary notebook sessions, and laptops with different processors or accelerators. Their inference speed, uptime, network path, and resource limits differ. A single fixed destination can leave capacity idle or create unpredictable response times.',
'Distributed systems sometimes improve tail behavior by scheduling across replicas and issuing a delayed duplicate. A duplicate may reduce time to first response when the original is slow, but consumes extra compute and may not stop immediately after a winner is chosen. C-Spec applies this trade-off to an LLM worker pool. The coordinator handles control and bookkeeping; workers load the model and generate text.',
'The project is an operational demonstrator: an operator selects a scheduling policy, submits a manual or automated prompt, and inspects worker status and recorded outcomes. It supports discussion of cost, latency, reliability, and empirical calibration.'
]),
('1.2 Problem, aim, and objectives',[
'The problem is to assign LLM requests when workers have different observed first-token times, outstanding work, and intermittent connectivity. The scheduler must choose using information available before generation, exclude unreachable workers, and retain enough evidence for policy comparison. A related decision is when to duplicate a request: hedging may shorten some waits but consumes additional compute and cost.',
'The aim is to build and evaluate a prototype scheduler across heterogeneous, separately hosted workers. Objectives are: implement authenticated job creation, worker heartbeat, claim, and result paths; persist request and attempt data; expose four policies; measure timing; support manual and automated prompt traffic; and document local and EC2 startup.',
'Evaluation objectives are to demonstrate that workers connect and complete prompts, show scheduler metadata, expose the adaptive predictor and its empirical outcome, and identify limits that motivate controlled benchmarking.'
]),
('1.3 Scope and assumptions',[
'Laptop workers use Ollama with qwen2.5:1.5b and stable IDs for the RTX 4060, GTX 1650 Ti, and HP systems. Kaggle notebooks load Qwen/Qwen2.5-1.5B-Instruct and are intended to use CPU mode. The EC2 t3.small host runs Ubuntu 24.04 and K3s for the coordinator. A Windows computer uses Minikube for the dashboard. Tailscale Funnel provides an HTTPS route to the EC2 coordinator.',
'The report uses source, screenshots, and project-session observations. No AWS billing export, continuous monitoring record, randomized benchmark, hardware telemetry, energy data, or independent availability study was supplied.'
]),
('1.4 Contributions and positioning',[
'C-Spec combines queue jobs for remote polling workers, dashboard-based policy selection, an adaptive per-worker time predictor with a one-sided residual adjustment, a rolling duplicate-work budget, and a practical split between EC2 control and remote inference.',
'The project is an experimental integration. Prior research already studies tail-latency hedging, online conformal calibration, dynamic LLM scheduling, and edge inference orchestration. C-Spec does not claim to introduce the first such idea. Its contribution is to make these concepts demonstrable on an accessible pool of notebook and laptop workers.'
]),
('1.5 Organization',[
'Chapter 2 reviews related work; Chapter 3 specifies requirements and environment; Chapter 4 describes architecture and algorithms; Chapter 5 documents implementation; Chapter 6 summarizes validation evidence; Chapter 7 analyzes results, cost, redundancy, and novelty; Chapter 8 concludes. Appendices include startup, evaluation, glossary, and source snapshot.'
])])

chapter('CHAPTER 2 — LITERATURE REVIEW',[
('2.1 Tail latency and hedged requests',[
'Dean and Barroso explain that large systems can have high tail latency even when average component latency appears acceptable. Their discussion includes delayed backup requests: if the primary is slow, a duplicate can race it and the first useful response is returned. This trades extra work for a possible reduction in long waits [1].',
'C-Spec duplicates a full LLM generation attempt. It does not split prefill and decode or migrate live generation state. A backup begins on another worker after a fixed or adaptive delay. The loser may have consumed compute before cancellation is requested.'
]),
('2.2 Online conformal calibration',[
'Adaptive conformal inference studies adjustment of prediction sets or bounds as outcomes arrive under changing distributions. Gibbs and Candès introduced online adaptation of a miscoverage level [2] and later analyzed online prediction under arbitrary distribution shifts [3]. Their theoretical guarantees depend on the specific formulation and assumptions.',
'C-Spec uses a simpler one-sided TTFT residual: r_i = max(0, y_i − yhat_i), with observed attempt TTFT y_i and a prediction yhat_i made before the outcome. The next upper estimate adds an empirical residual quantile to the point prediction. A worker-specific alpha is adjusted after observing whether the outcome exceeded the upper estimate. This ACI-style empirical prototype is not a complete implementation of the cited methods and does not guarantee 90% service-level coverage.'
]),
('2.3 LLM serving and edge scheduling',[
'Llumnix studies dynamic scheduling of LLM serving requests, including state-aware mechanisms [4]. C-Spec does not migrate KV cache or generation state; it runs independent attempts, which is simpler but can waste work.',
'DistServe separates prefill and decode resources to optimize goodput [5]. C-Spec schedules whole requests and does not separate these phases. LMEdge studies QoS-aware orchestration over edge clusters [6], demonstrating that this is an active area. C-Spec lacks full resource telemetry and does not model memory, energy, or output quality.'
]),
('2.4 Comparison',[
'Table 2.1 compares these research scopes with the prototype. The point is to position C-Spec accurately: it shares ideas with prior work but does not reproduce production-scale orchestration or formal guarantees.'
])])
tbl(['Work','Research focus','C-Spec relationship'],[
['The Tail at Scale [1]','Tail latency and delayed duplicates.','Delayed full-generation hedge with a work budget.'],
['Adaptive conformal inference [2], [3]','Online calibration under distribution shift.','Simplified empirical one-sided residual adjustment.'],
['Llumnix [4]','Dynamic LLM scheduling and state-aware rescheduling.','No state migration; independent attempts.'],
['DistServe [5]','Separate prefill/decode and optimize goodput.','Schedules whole jobs.'],
['LMEdge [6]','QoS-aware edge orchestration.','Small prototype without full resource telemetry.']],doc.paragraphs[-1],[1.2,2.1,2.4])

chapter('CHAPTER 3 — SYSTEM SPECIFICATIONS',[
('3.1 Functional requirements',[
'The coordinator authenticates dashboard and worker requests; creates jobs; exposes worker heartbeat and claim routes; accepts results; stores job status and timing; and supplies metrics and worker status to the UI.',
'The dashboard lists workers, reachability, model ID, active count, network RTT when available, and errors. It selects among four policies, accepts manual input, or submits an automated batch from 100 preset prompts. Controls include output-token limit, fixed hedge delay, adaptive TTFT target, and duplicate budget.',
'Workers heartbeat, claim eligible jobs, infer on the local runtime, measure first-token and completion times, and submit results. Kaggle uses notebook-managed inference; laptops use Ollama.'
]),
('3.2 Non-functional requirements',[
'Workers should reach the coordinator without sharing a LAN; outbound HTTPS polling is sufficient. Bearer tokens protect API routes. Request records should preserve policy, prompt length, assignments, attempt times, winner, hedge state, prediction fields, and outcome.',
'Coordinator and dashboard are containerized. Kubernetes manifests support local Minikube and K3s deployment. Laptop workers are independent Compose projects. The coordinator does not load the model; inference resources are consumed on Kaggle and laptop hosts.'
]),
('3.3 Software and hardware environment',[
'The coordinator is Python/FastAPI with SQLite. The dashboard is Streamlit. Laptop workers use asynchronous HTTP and Ollama. Kaggle workers use Hugging Face Transformers. The EC2 screenshot shows a t3.small, 2 vCPU, approximately 1.9 GiB RAM, Ubuntu 24.04, and a 16 GiB gp3 EBS volume. K3s reports one Ready control-plane node. The SQLite PVC uses local-path storage.',
'Minikube runs on the Windows development computer. Tailscale Funnel maps an HTTPS URL to the EC2 NodePort. Workers are clients outside Kubernetes, not nodes in an all-machine cluster. CPU-only Kaggle avoids reliance on a notebook GPU but will generally have higher inference latency.'
]),
('3.4 Cost model',[
'The AWS screenshot establishes resource configuration, not the bill. It does not show instance uptime, transfer, snapshots, discounts, credits, or taxes. No exact dollar total is asserted.',
'Estimate cloud cost from actual EC2 billable hours times the Mumbai-region rate, EBS storage prorated by GiB-month, snapshots, transfer, and other metered services. Use Cost Explorer or a billing export for the chosen date range. Report Kaggle usage and laptop electricity separately; neither is captured in the EC2 bill.'
])])
tbl(['Resource','Observed configuration','Caveat'],[
['EC2','t3.small, Ubuntu 24.04, 2 vCPU.','One coordinator host; cost depends on uptime and region.'],
['EBS','16 GiB gp3.','Persistent storage and snapshots can add charges.'],
['Kaggle','CPU-only target sessions.','Temporary, may stop, inference can be slow.'],
['Laptops','Ollama on three heterogeneous hosts.','No energy or total-cost measurement supplied.'],
['Cost evidence','No AWS billing export.','Dollar amount intentionally omitted.']],doc.paragraphs[-1],[1.1,2.0,2.6])

chapter('CHAPTER 4 — SYSTEM DESIGN',[
('4.1 Architecture',[
'Figure 4.1 separates control from inference. The Windows dashboard calls the EC2 coordinator over HTTPS. FastAPI authenticates, records request state, selects workers, and queues attempts. Kaggle and laptop workers poll, run local inference, and submit results. SQLite is mounted from a persistent volume on the EC2 node.',
'This is a hybrid application, not a single Kubernetes cluster spanning all machines. Kubernetes manages the coordinator and dashboard; remote workers are external clients. Outbound polling avoids inbound ports on worker machines, while Funnel supplies an internet path. The EC2 node, coordinator, database volume, and Funnel route remain critical dependencies.'
])])
fig(arch,'Figure 4.1. C-Spec control and inference architecture.',doc.paragraphs[-1])
chapter('',[
('4.2 Job lifecycle',[
'The UI sends prompt, model, output limit, policy, and parameters. The coordinator validates the API token, identifies live matching workers, computes outstanding counts and predictions, selects a primary, and stores the payload. Workers heartbeat and poll the claim endpoint. A matching worker receives a lease and attempt. It generates, measures first output and completion, and submits text. The coordinator resolves the winner, records results, updates adaptive state, and returns data for the dashboard.',
'Queue workers submit completed output before the UI retrieves it. Worker-side TTFT is therefore distinct from browser-visible end-to-end TTFT. A separate chat route supports streaming, and its timing must not be mixed with queue metrics.'
]),
('4.3 Persistence and security',[
'SQLite at /data/requests.sqlite3 stores jobs, request summaries, attempts, worker state, and calibration alpha. The PVC survives a container restart on the same host, but local-path storage is not replicated and does not follow a lost EC2 node. It is persistence, not business continuity.',
'The API token authenticates the dashboard; a separate worker token authenticates workers. Values are injected from Kubernetes Secrets or notebook secrets. Funnel provides HTTPS transport but the endpoint is internet reachable. Tokens must remain out of source control and public documents. The prototype has not been independently penetration tested.'
]),
('4.4 Scheduling policies',[
'Round robin rotates among reachable model-compatible workers. Least outstanding chooses from those with the smallest queued or leased count and rotates ties. It is a queue proxy, not direct CPU utilization or a completion-time model.',
'Fixed-delay hedge starts a primary and may launch a backup after a configured wait if another matching worker is reachable. The first usable response wins. Adaptive conformal selects the worker with the lowest predicted upper TTFT. If its upper estimate exceeds the target and a backup and budget are available, it queues a backup with a derived delay clamped to limits.',
'Hedging trades latency risk for additional inference work. Cancellation is requested for a loser, but output already generated is not undone and the prototype does not prove immediate worker termination.'
]),
('4.5 Adaptive predictor',[
'The feature vector in adaptive.py is [1, prompt_chars/256, active_requests, network_rtt_ms/100]. With no history the predictor uses a cold-start fallback. Early history uses worker median with feature adjustment. At six usable samples it fits a small ridge-linear predictor. Per-worker history reflects different hardware distributions.',
'For each usable observation, the residual is max(0, observed TTFT − predicted TTFT). An empirical residual quantile is added to the point prediction. Alpha starts at 0.10 and is adjusted after eligible outcomes based on whether observed time exceeded the bound, with a bounded range. In the queue path, RTT is passed as zero, so this feature adds no measured network signal there.',
'The budget counts recent and pending adaptive hedges. It limits frequency, not GPU-seconds or energy. Observed upper-bound coverage is a sample statistic and not a future guarantee.'
]),
('4.6 Redundancy boundary',[
'Multiple workers give executor alternatives and allow a hedge. However, the coordinator is one replica on one EC2 K3s node with local-path SQLite. There is no demonstrated database replication, failover coordinator, cross-region recovery, or restore drill. A container restart is not host redundancy.'
])])

chapter('CHAPTER 5 — SYSTEM IMPLEMENTATION',[
('5.1 Coordinator',[
'The FastAPI app implements token checks, schema initialization, worker registry, job queue, policy choice, attempts, result resolution, request logging, and metric aggregation. Jobs move through queued, leased, and done states. Heartbeats record identity, model, status, and last-seen time. API routes distinguish dashboard authorization from worker authorization.',
'The EC2 coordinator runs under K3s. An image is imported into containerd, and a Deployment mounts the PVC. A Service exposes the coordinator through NodePort; Funnel forwards HTTPS traffic to that port. Minikube is used for local dashboard and development. Local and EC2 manifests serve different roles and should not be applied interchangeably.'
]),
('5.2 Workers',[
'Laptop workers run an Ollama service and a worker process in an independent Compose project. The worker streams Ollama output, timestamps the first chunk, collects the answer, and submits a result. Environment variables provide worker ID, coordinator URL, and worker token. Each laptop folder is separately configured.',
'Kaggle workers load the model and tokenizer from Hugging Face, then heartbeat and poll. The downloaded model was about 3.09 GB in one reported setup. Model loading can take several minutes; notebook sessions are temporary and can stop. The target final configuration uses CPU accelerator mode.'
]),
('5.3 Dashboard and automation',[
'The Streamlit UI has policy controls, worker refresh, manual prompt form, automated prompt mode, result display, and recorded metrics. It estimates prompt tokens as characters divided by four; this is not exact tokenizer output.',
'Automated mode selects from 100 presets and lets the operator choose a batch count and delay. This supports demonstrations without manually entering every prompt. It is a traffic generator, not a representative benchmark dataset. Fair comparisons should replay identical prompts and conditions.'
])])
fig(Path(r'C:\Users\sreeh\AppData\Local\Temp\codex-clipboard-07946219-97ae-4eda-910a-d5301402b1cc.png'),'Figure 5.1. Manual and automated prompt entry in the dashboard.',doc.paragraphs[-1])
chapter('',[
('5.4 Operational behavior',[
'Workers retry after transient HTTP errors. A 502 may indicate the Funnel cannot reach the NodePort or coordinator; a 401 indicates a token mismatch. Idle means connected and waiting. A prompt stuck in queue should be diagnosed by checking queue age, worker heartbeats, claims, and leases before submitting more prompts.',
'The dashboard lists worker status and request metrics. SQLite can be inspected for debugging, but manual edits to live job state risk inconsistent leases. Back up first and verify the target state before modifying records.'
])])

chapter('CHAPTER 6 — SYSTEM TESTING AND VALIDATION',[
('6.1 Evidence boundary',[
'Evidence consists of user-provided command outputs, screenshots, and observations during implementation. It includes K3s readiness, coordinator health, dashboard connectivity, worker registration and heartbeat, successful job completion, and recorded policy metrics. These are integration checks for the demonstrated configuration. This report does not claim an automated test suite was run.',
'A successful job shows that the path worked for that request. It does not show sustained availability, statistical policy superiority, throughput capacity, or recovery after data loss.'
]),
('6.2 Observed integration',[
'The EC2 K3s node and coordinator pod reached Ready/Running. Health checks returned ok. Kaggle initially saw an empty claim when no job waited, then later loaded the model, claimed queued jobs, returned text, and sent heartbeats. An older backlog delayed a newer prompt, showing that queued request ordering and age matter.',
'A dashboard screenshot showed six reachable worker rows spanning Kaggle sessions and the RTX 4060, GTX 1650 Ti, and HP laptops. This is a point-in-time view; it does not prove simultaneous execution or continuous availability.',
'Records were supplied for round robin, least outstanding, fixed-delay hedge, and adaptive conformal. They contain assignments, hedge flags, winner roles, TTFT, and adaptive fields. They prove the paths were exercised, not that the scheduler improved counterfactual latency.'
]),
('6.3 Validation matrix',[
'Table 6.1 separates observed checks from further tests needed for a rigorous evaluation.'
])])
tbl(['Area','Observed evidence','Still required'],[
['Kubernetes','Node Ready and coordinator Running.','Failure and restart drill.'],
['API','Health HTTP 200; intermittent 502s reported.','Continuous availability measurement.'],
['Authentication','Separate tokens configured; a mismatch caused 401.','Rotation and least-privilege review.'],
['Workers','Multiple IDs registered and visible.','Sustained uptime and concurrent-load tests.'],
['Job lifecycle','Successful claims, generations, results.','Systematic retry and lease-expiry tests.'],
['Policies','Example records for four policies.','Controlled repeated comparison.'],
['Adaptive','Ten prediction attempts in shown snapshot.','Larger coverage study with uncertainty.'],
['Recovery','No restore evidence supplied.','Independent backup and restoration test.']],doc.paragraphs[-1],[1.1,2.1,2.4])
chapter('',[
('6.4 Reproducibility and threats to validity',[
'Keep model version, worker membership, prompt set, output limit, adaptive target, and warm/cold state fixed. Randomize policy order, repeat runs, use run IDs, and preserve per-attempt data. Separate worker TTFT from end-to-end browser TTFT. Report quantiles with sample count and uncertainty intervals.',
'Current samples are opportunistic. Prompts vary, workers change, model warm state differs, notebook sessions may be cold, and runtimes are heterogeneous. Metrics combine records from multiple times. These factors prevent causal attribution to the policy alone.'
])])

chapter('CHAPTER 7 — RESULTS AND ANALYSIS',[
('7.1 Recorded metrics',[
'Figure 7.2 shows a provided dashboard snapshot: 118 requests, 3% hedge rate, P50 TTFT 1,774 ms, P95 TTFT 8,140 ms, 100% observed adaptive upper-bound coverage, and 10 adaptive attempts. These values describe the demonstration at that point in time.',
'The coverage value means eligible attempts in that snapshot did not exceed recorded upper estimates. The denominator is ten; it is not proof of 90% future coverage. A different prompt distribution or worker pool may yield different results.'
])])
fig(Path(r'C:\Users\sreeh\AppData\Local\Temp\codex-clipboard-9d777cd4-b269-4c1a-aeb7-ba08b352b2cb.png'),'Figure 7.2. Recorded dashboard metrics snapshot.',doc.paragraphs[-1])
chapter('',[
('7.2 Policy observations',[
'Round-robin records show assignments across worker IDs; least-outstanding uses queued/leased counts; fixed-delay records show backup activity; adaptive records include prediction, bound, target, and budget. These demonstrate code paths and produce inspectable metadata. Records were gathered under different worker availability and should not be combined into a head-to-head score.'
]),
('7.3 Latency and efficiency',[
'The difference between P50 and P95 indicates a long tail in the combined snapshot. P95 depends on prompt mix, model warm state, worker availability, and sample count. Worker-side first-token time excludes some queue, network, coordinator, and browser delay. User-experience claims need browser-side timing from submission to first visible text.',
'Efficiency includes TTFT, completion, tokens per second, utilization, energy, and wasted work. Loser output chunks are a proxy for generated work before cancellation, not a direct measurement of GPU operations, CPU-seconds, or joules. Compare matched hedged and unhedged workloads and record total tokens and device utilization.'
]),
('7.4 Cloud cost',[
'The EC2 and EBS settings are known, but uptime and billing data are not. The report therefore gives no dollar estimate. Use AWS billing export or Cost Explorer for the project dates; add EC2 instance hours, 16 GiB gp3, snapshots, transfer, and metered services. Report credits separately. Laptop electricity, Kaggle resource use, and maintenance time are outside the AWS invoice.'
]),
('7.5 Reliability and business redundancy',[
'Multiple workers provide compute alternatives. They do not remove the single coordinator dependency. One EC2 instance, one K3s node, one coordinator replica, local-path SQLite, and one Funnel route are single points of failure. No replicated database, recovery environment, restore test, RTO, or RPO was evidenced. The current project does not prove business-grade redundancy.',
'A continuity plan should include independent database backups and restore drills, multi-replica coordinator capacity, replicated persistence, health-checked ingress, a recovery environment, and measured time and data-loss objectives.'
]),
('7.6 Novelty and validity',[
'C-Spec is best positioned as an educational demonstrator integrating policy comparison, remote polling workers, a per-worker latency predictor, and budget-aware hedging. Its constituent ideas have prior art [1]–[6]. Avoid claiming it is the first heterogeneous LLM scheduler.',
'Validity is limited by uncontrolled prompt mix, concurrency, worker uptime, cold/warm states, and inference runtimes. Token estimates are approximate; end-to-end TTFT and energy are not measured. Ten adaptive attempts are too few to claim robust calibration. Alpha is a controller state, not a guaranteed probability.'
])])

chapter('CHAPTER 8 — CONCLUSION AND FUTURE SCOPE',[
('8.1 Conclusion',[
'C-Spec demonstrates a functioning path from a dashboard prompt to a remote model worker and recorded coordinator metrics. It supports four policies, manual and automated traffic, notebook and laptop workers, persistent records, and an adaptive TTFT estimate with a duplicate-work budget. The coordinator runs on EC2 K3s.',
'The 118-request snapshot is descriptive, not a controlled benchmark or SLA. Worker diversity provides executor alternatives, while the single coordinator and SQLite volume do not provide business-grade redundancy. Cloud cost remains unquantified without billing records.'
]),
('8.2 Future work',[
'Build a controlled harness to replay the same 100 prompts under each policy, with fixed output limits, warm-up, randomized policy order, and repeated runs. Report P50/P90/P95/P99, confidence intervals, queue time, completion, failures, and duplicate tokens.',
'Add exact tokenizer counts, browser-visible end-to-end TTFT, resource utilization, power, and request queue time. Improve adaptive prediction with drift detection, minimum-sample handling, hardware-specific calibration, and coverage plots over time.',
'Strengthen reliability with external or replicated persistence, backups and restore drills, redundant coordinator capacity, stable ingress, secrets rotation, and defined recovery objectives. Quantify AWS billing and worker-side costs to compare cost per successful request.',
'Use controlled experiments to test whether observed hedging benefits justify extra work. Position novelty through reproducible evaluation against baselines rather than broad first-of-kind claims.'
]),
('8.3 Closing statement',[
'The project’s strongest result is an inspectable cross-environment demonstration. Its most useful next step is controlled measurement and tested recovery, so claims remain aligned with implementation.'
])])

# Operational appendices.
h('APPENDIX A — STARTUP AND DEMONSTRATION PROCEDURE')
for title,items in [
('A.1 Start EC2 coordinator',['Start EC2 and connect with the configured SSH method. Confirm the K3s node and coordinator pod are healthy. Check the local health route. Verify Funnel forwards HTTPS to the expected coordinator NodePort. Do not start workers until public health succeeds.','Keep API_TOKEN and WORKER_TOKEN secret. The dashboard needs the EC2 API token; each worker needs the worker token.']),
('A.2 Start dashboard',['On Windows, open PowerShell in the repository. Start Minikube and verify the UI Deployment is Ready. Confirm COORDINATOR_URL targets the EC2 Funnel URL and API token matches. Open the dashboard with the Minikube service address. A 401 indicates token mismatch.']),
('A.3 Start laptop workers',['Start Docker Desktop and use the correct folder: c-spec-worker1 for RTX 4060, c-spec-worker2 for GTX 1650 Ti, c-spec-worker3 for HP. Set the current coordinator URL and worker token in that PowerShell session. Start Ollama, ensure qwen2.5:1.5b exists, build and start the worker, check logs, and confirm its ID in the dashboard.']),
('A.4 Start Kaggle CPU workers',['Open the worker notebook, store coordinator URL and worker token as Kaggle Secrets, enable Internet, select CPU (None), run cells in order, wait for model load, and leave the poller running. Use unique IDs for separate notebook sessions.']),
('A.5 Run prompts',['Choose a policy. Use Manual prompt for one request. Use Automated demo traffic to select a batch from the 100 presets and a delay. Start with a small batch to avoid backlog. Idle means the worker is waiting; verify jobs move queued, leased, then done.']),
('A.6 Stop safely',['Stop Kaggle polling and laptop Compose services when finished. Stop EC2 when it is no longer needed to limit charges, after preserving required backups. Verify retention needs before deleting volumes or snapshots.'])]:
    h(title,2)
    for x in items: ptext(x)

h('APPENDIX B — RECOMMENDED EXPERIMENT PROTOCOL')
for title,items in [
('B.1 Question',['Example: does adaptive scheduling reduce end-to-end P95 TTFT versus round robin and least outstanding under the same worker pool, and what extra work does it create? Predefine the primary metric, practical effect size, and null hypothesis.']),
('B.2 Controls',['Keep model, workers, prompt set, output limit, and warm/cold state fixed. Warm workers, randomize policy order, repeat runs, and use a unique run ID. Record prompt ID/hash, exact token count, policy parameters, queue time, attempts, TTFT, completion, winner, loser tokens, utilization, model tag, and errors.']),
('B.3 Analysis',['Report sample size and failures. Compute latency quantiles with bootstrap intervals. Compare matched prompt IDs and paired differences. Report hedge rate, backup win rate, total generated tokens, failures, and adaptive coverage with denominator and uncertainty. Calculate cost from actual AWS billing and separate laptop and Kaggle resource use.']),
('B.4 Acceptance',['Define an effect size, confidence criterion, and work-cost ceiling before claiming improvement. Feature operation can be demonstrated without claiming superiority. Production readiness also requires recovery, security, and capacity tests.'])]:
    h(title,2)
    for x in items: ptext(x)

h('APPENDIX C — REQUIREMENT TRACEABILITY AND GLOSSARY')
tbl(['Concept','Implementation / interpretation'],[
['Worker registry','Heartbeat routes and dashboard Workers table.'],['Queue lifecycle','Create, claim, lease, result routes and worker pollers.'],['Four policies','Coordinator selection and backup branches.'],['Adaptive predictor','Coordinator forecast functions and adaptive.py.'],['Automated traffic','Dashboard contains 100 preset prompts.'],['Persistence','SQLite at /data/requests.sqlite3 on a PVC.'],['Cloud control plane','EC2 t3.small; single K3s node and replica.'],['Worker redundancy','Executor alternatives; not coordinator high availability.'],['Cost','No bill supplied; use actual cloud and worker usage.']],doc.paragraphs[-1],[1.6,3.3])
for term,definition in [('Attempt','One generation execution on one worker.'),('Hedge','A delayed duplicate attempt, subject to worker and budget availability.'),('Calibration alpha','A controller parameter for empirical residual quantiles, not a guarantee.'),('End-to-end TTFT','Time from user submission to first visible output; not fully measured on queue path.'),('Worker TTFT','Elapsed time from attempt start to first generated chunk.'),('Upper-bound coverage','Observed fraction of eligible outcomes below their stored empirical upper estimate.'),('Worker','A process polling the coordinator and running local model inference.')]:
    q=ptext(term+'. '+definition); q.paragraph_format.first_line_indent=Inches(0)

h('APPENDIX D — SOURCE CODE SNAPSHOT')
ptext('This appendix reproduces source files in the workspace when this report was prepared. Runtime secrets are environment-provided and are not included. Rebuilds may differ; record a source-control commit when reproducing results.')
files=[('D.1 Coordinator API','c-spec-coordinator/coordinator/app.py'),('D.2 Adaptive predictor','c-spec-coordinator/coordinator/adaptive.py'),('D.3 Dashboard','c-spec-coordinator/ui/app.py'),('D.4 RTX 4060 worker','c-spec-worker1/worker/app.py'),('D.5 GTX 1650 Ti worker','c-spec-worker2/worker/app.py'),('D.6 HP worker','c-spec-worker3/worker/worker.py'),('D.7 Kubernetes manifest','k8s/app.yaml'),('D.8 Coordinator Dockerfile','c-spec-coordinator/coordinator/Dockerfile'),('D.9 Dashboard Dockerfile','c-spec-coordinator/ui/Dockerfile'),('D.10 Laptop Compose','c-spec-worker1/compose.yaml')]
for title,rel in files:
    h(title,2); src=ROOT/rel
    if not src.exists(): ptext('Source file unavailable: '+rel); continue
    ptext('Source path: '+rel+'.')
    content=src.read_text(encoding='utf-8',errors='replace')
    content=re.sub(r'https://[A-Za-z0-9.-]+\.tail5be266\.ts\.net:8443','https://<EC2-FUNNEL-HOST>:8443',content)
    for line in content.splitlines():
        p=doc.add_paragraph(style='Code Listing'); p.add_run(line if line else ' ')

h('REFERENCES')
refs=[
'[1] J. Dean and L. A. Barroso, “The Tail at Scale,” Communications of the ACM, vol. 56, no. 2, pp. 74–80, 2013, doi: 10.1145/2408776.2408794.',
'[2] R. J. Gibbs and E. Candès, “Adaptive Conformal Inference Under Distribution Shift,” Advances in Neural Information Processing Systems, vol. 34, pp. 1660–1672, 2021.',
'[3] R. J. Gibbs and E. Candès, “Conformal Inference for Online Prediction with Arbitrary Distribution Shifts,” Journal of Machine Learning Research, vol. 25, no. 162, pp. 1–36, 2024.',
'[4] B. Sun et al., “Llumnix: Dynamic Scheduling for Large Language Model Serving,” Proceedings of the 18th USENIX Symposium on Operating Systems Design and Implementation, pp. 173–191, 2024.',
'[5] W. Zhong et al., “DistServe: Disaggregating Prefill and Decoding for Goodput-optimized Large Language Model Serving,” Proceedings of the 18th USENIX Symposium on Operating Systems Design and Implementation, 2024.',
'[6] S. Farahani et al., “LMEdge: QoS-Aware LLM Inference Orchestration on Edge Clusters,” arXiv:2607.17175, 2026, preprint.',
'[7] P. Mell and T. Grance, “The NIST Definition of Cloud Computing,” NIST Special Publication 800-145, 2011, doi: 10.6028/NIST.SP.800-145.',
'[8] C-Spec source repository, README and implementation files, Team 3, accessed Dec. 1, 2026.',
'[9] Kubernetes Documentation, “Deployments,” https://kubernetes.io/docs/concepts/workloads/controllers/deployment/, accessed Dec. 1, 2026.',
'[10] Minikube Documentation, “Start Minikube,” https://minikube.sigs.k8s.io/docs/start/, accessed Dec. 1, 2026.',
'[11] Tailscale Documentation, “Tailscale Funnel,” https://tailscale.com/docs/features/tailscale-funnel, accessed Dec. 1, 2026.',
'[12] Hugging Face, “Qwen2.5-1.5B-Instruct model card,” https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct, accessed Dec. 1, 2026.']
for ref in refs:
    p=ptext(ref); p.paragraph_format.left_indent=Inches(.28); p.paragraph_format.first_line_indent=Inches(-.28)

doc.core_properties.title='C-Spec Heterogeneous LLM Scheduler Project Report'; doc.core_properties.subject='Introduction to Cloud Computing, Team 3'; doc.core_properties.author='Sreehari Sathyajith; Rohan U; Swarna Sri Ashwika'
upd=doc.settings._element.find(qn('w:updateFields'))
if upd is None: upd=OxmlElement('w:updateFields'); doc.settings._element.append(upd)
upd.set(qn('w:val'),'true')
doc.save(OUT)
print('Created',OUT,'bytes',OUT.stat().st_size,'paras',len(doc.paragraphs),'tables',len(doc.tables),'sections',len(doc.sections))
