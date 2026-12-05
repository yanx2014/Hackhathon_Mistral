import json, math, os
from datetime import datetime, timezone
from uuid import uuid4
from .prompts import SYSTEM_PROMPT

ACTIONS = {'KEEP', 'ROLLBACK_PROMPT', 'PAUSE'}

def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError('Expected finite nonnegative number')
    return value

def build_context(forecast, current_cost, budget, current_prompt, evaluations):
    if (forecast['metric'], forecast['unit'], forecast['interval_seconds'], forecast['horizon']) != ('cost','USD/min',60,10):
        raise ValueError('Unexpected forecast contract')
    values = forecast['predicted_values']
    if len(values) != 10: raise ValueError('Expected ten predictions')
    total = sum(number(v) for v in values)
    if not math.isclose(total, number(forecast['predicted_total']), abs_tol=1e-8): raise ValueError('Forecast total mismatch')
    cutoff = datetime.fromisoformat(forecast['cutoff_timestamp'])
    if cutoff.tzinfo is None: raise ValueError('Timezone required')
    if not all(isinstance(forecast[k], str) and forecast[k] for k in ('forecast_id','agent_id')): raise ValueError('Missing IDs')
    if current_prompt not in ('v1','v2'): raise ValueError('Unknown prompt')
    current_cost, budget = number(current_cost), number(budget)
    if budget == 0: raise ValueError('Budget must be positive')
    e = {k: number(evaluations[k]) for k in ('accuracy_v1','accuracy_v2','avg_cost_v1','avg_cost_v2') if evaluations.get(k) is not None}
    if any(e.get(k,0)>1 for k in ('accuracy_v1','accuracy_v2')): raise ValueError('Accuracy must be in [0,1]')
    allowed = len(e)==4 and current_prompt=='v2' and e['accuracy_v1']>=e['accuracy_v2'] and e['avg_cost_v1']<e['avg_cost_v2']
    projected = current_cost + total
    return {'forecast': {k:forecast[k] for k in ('forecast_id','agent_id','metric','unit','cutoff_timestamp','predicted_values','predicted_total')}, 'current_cost_usd':current_cost,'budget_usd':budget,'projected_cost_usd':round(projected,8),'budget_at_risk':projected>budget,'current_prompt':current_prompt,'evaluations':e,'rollback_allowed':allowed}

def validate_decision(decision, context):
    if not isinstance(decision,dict) or set(decision)!= {'action','reason'} or not isinstance(decision['action'],str) or decision['action'] not in ACTIONS or not isinstance(decision['reason'],str) or not decision['reason'].strip() or len(decision['reason'])>2000:
        raise ValueError('Invalid model response')
    if decision['action']=='ROLLBACK_PROMPT' and not context['rollback_allowed']: raise ValueError('Unsafe rollback')
    if decision['action']!='KEEP' and not context['budget_at_risk']: raise ValueError('Unnecessary intervention')
    return decision

def call_mistral(context):
    from dotenv import load_dotenv
    from mistralai import Mistral
    from langfuse import get_client
    load_dotenv()
    model = os.getenv('MISTRAL_MODEL','mistral-large-4')
    client = Mistral(api_key=os.environ['MISTRAL_API_KEY'])
    lf = get_client()
    messages = [{'role':'system','content':SYSTEM_PROMPT},{'role':'user','content':json.dumps(context,allow_nan=False)}]
    try:
        with lf.start_as_current_observation(name='agentwatch-supervisor',as_type='generation',model=model,input=messages,metadata={'agent_id':'supervisor','forecast_id':context['forecast']['forecast_id']}) as gen:
            response=client.chat.complete(model=model,messages=messages,response_format={'type':'json_object'})
            content=response.choices[0].message.content
            if isinstance(content,list): content=''.join(c.text for c in content if c.type=='text')
            usage=response.usage
            gen.update(output=content,usage_details={k:v for k,v in {'input':usage.prompt_tokens,'output':usage.completion_tokens,'total':usage.total_tokens}.items() if v is not None} if usage else None)
            return validate_decision(json.loads(content),context)
    finally: lf.flush()

def recommend(forecast,current_cost,budget,current_prompt,evaluations,*,decider=call_mistral):
    context=build_context(forecast,current_cost,budget,current_prompt,evaluations)
    decision=validate_decision(decider(context),context)
    return {'recommendation_id':str(uuid4()),'forecast_id':forecast['forecast_id'],'agent_id':forecast['agent_id'],'created_at':datetime.now(timezone.utc).isoformat(),'cutoff_timestamp':forecast['cutoff_timestamp'],'current_prompt':current_prompt,'target_prompt':'v1' if decision['action']=='ROLLBACK_PROMPT' else None,'status':'PENDING',**decision,'context':context,'projected_cost_usd':context['projected_cost_usd'],'budget_usd':budget}
