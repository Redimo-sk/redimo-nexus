# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Local first-chat direction and a projection of real assigned migration work."""
from contextlib import contextmanager
import re
import uuid


class GoalSchemaUnavailable(Exception):
    pass


_OWNER_LABEL = re.compile(
    r"^(?:#{1,4}\s+)?(?:\*\*)?(?:prvá\s+|záverečná\s+)?otázka\s+(?:pre|na)\s+"
    r"(?:vlastníka|majiteľa|CEO|vás)\b(?:\*\*)?\s*[:?]?\s*(?:\*\*)?\s*", re.I)
_QUESTION_START = re.compile(
    r"^(?:ktor\w*|ak[áéíýúoým]\w*|kto|kde|kedy|koľko|čo|prečo|môž\w*|chce\w*|"
    r"potvrd\w*|má\w*|ste|je|sú)\b", re.I)


def final_question(body):
    """Quote only a short final public question. An owner label is stronger evidence."""
    if not body or re.search(r"</?(?:think|analysis|reasoning)\b",body,re.I):
        return None, False
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines or sum(line.startswith(('```','~~~')) for line in lines)%2:
        return None, False
    line = re.sub(r"^(?:[-*]|\d+[.)])\s+", "", lines[-1])
    if line.startswith(('>','`')):
        return None, False
    label = _OWNER_LABEL.match(line)
    directed = bool(label) or (len(lines)>1 and bool(_OWNER_LABEL.fullmatch(lines[-2])))
    if label:
        line = line[label.end():]
    if line.startswith('**') and line.endswith('**'):
        line = line[2:-2].strip()
    question = re.split(r"(?<=[.!?])\s+",line)[-1].strip()
    if (not question.endswith('?') or not 4<=len(question)<=240 or
            any(char in question for char in ('`','<','>','[',']')) or
            (not directed and not _QUESTION_START.match(question))):
        return None, False
    return question, directed


def utc(value):
    return value.isoformat()+'Z' if value else None


class ChatGoal:
    def __init__(self, onboarding):
        self.onboarding = onboarding
        self.store = onboarding.store

    @contextmanager
    def cursor(self):
        with self.store.cursor() as cur:
            try:
                yield cur
            except self.store.driver.MySQLError as err:
                if err.args and err.args[0] in (1142,1146,1305,1370):
                    raise GoalSchemaUnavailable from None
                raise

    def snapshot(self):
        # Record and worker identity must agree at the instant we read a sending
        # row. assign() holds this same lock until its worker is registered.
        with self.onboarding.activity_lock, self.cursor() as cur:
            cur.execute("SELECT * FROM owner_console_goal_history ORDER BY revision DESC LIMIT 1")
            direction = cur.fetchone()
            goal = {'revision':int(direction['revision']) if direction else 0,'source':'none','text':None,
                    'phase':'none','actor':None,'actor_id':None,'set_at':None,'tasks':[],
                    'linked_request_id':None,'context':None,'task_text':None,'work_phase':'none'}
            linked = None
            if direction and direction['goal_text'] is not None:
                linked = direction['linked_request_id']
                goal.update(source='owner',text=direction['goal_text'],phase='direction',actor=direction['actor'],
                            actor_id=str(direction['actor_id']),set_at=utc(direction['set_at']),linked_request_id=linked)
            query = """SELECT w.* FROM owner_console_goal_work w WHERE NOT EXISTS (
                SELECT 1 FROM owner_console_goal_work newer
                WHERE newer.provider=w.provider AND newer.attempt_no>w.attempt_no)"""
            params = ()
            if linked:
                query += " AND w.provider=(SELECT provider FROM owner_console_goal_work WHERE request_id=%s)"
                params = (linked,)
            cur.execute(query+" ORDER BY w.submitted_at,w.request_id",params)
            rows = list(cur.fetchall())
            if not rows:
                return goal
            goal['task_text'] = self.onboarding.task_title
            if goal['source']!='owner':
                cur.execute("SELECT MIN(submitted_at) AS assigned FROM owner_console_goal_work")
                goal.update(source='task',text=self.onboarding.task_title,actor=rows[0]['actor'],
                            actor_id=str(rows[0]['actor_id']),set_at=utc(cur.fetchone()['assigned']))
            for row in rows:
                row['status'] = self.onboarding.effective_attempt_status(row)
                goal['tasks'].append({
                    'request_id':row['request_id'],'provider':row['provider'],'attempt_no':row['attempt_no'],
                    'mode':row['mode'] or self.onboarding.default_mode(row['provider']),
                    'status':row['status'],'submitted_at':utc(row['submitted_at']),'answered_at':utc(row['answered_at'])})
            statuses = {row['status'] for row in rows}
            goal['work_phase'] = 'sending' if 'sending' in statuses else 'uncertain' if 'uncertain' in statuses else 'not_sent' if 'not_sent' in statuses else 'answered'
            answered = [row for row in rows if row['status']=='answered']
            if answered:
                newest = max((row['answered_at'] for row in answered if row['answered_at']),default=None)
                last = [row for row in answered if row['answered_at']==newest]
                # Simultaneous or undated legacy replies cannot establish turn order.
                if len(last)==1:
                    row = last[0]
                    cur.execute("SELECT reply FROM owner_migration_attempt WHERE request_id=%s AND status='answered'",
                                (row['request_id'],))
                    reply = cur.fetchone()
                    question,directed = final_question(reply['reply'] if reply else None)
                    if question:
                        goal['context'] = dict(text=question,request_id=row['request_id'],provider=row['provider'])
                        if directed and goal['work_phase']=='answered':
                            goal['work_phase']='awaiting_owner'
            if goal['source']=='task' or linked:
                goal['phase'] = goal['work_phase']
            return goal

    def change(self, data):
        if not isinstance(data,dict) or set(data)-{'request_id','expected_revision','text','linked_request_id'}:
            raise ValueError('invalid_goal_request')
        rid = str(uuid.UUID(data['request_id']))
        expected = data['expected_revision']
        if type(expected) is not int or not 0<=expected<2**53-1:
            raise ValueError('invalid_goal_revision')
        text = data['text']
        if text is not None:
            if not isinstance(text,str) or not text.isprintable():
                raise ValueError('invalid_goal_text')
            text = text.strip()
            if not 1<=len(text)<=240:
                raise ValueError('invalid_goal_text')
        link = data.get('linked_request_id')
        if link is not None:
            if text is None:
                raise ValueError('invalid_goal_link')
            link = str(uuid.UUID(link))
        with self.cursor() as cur:
            cur.execute("CALL owner_change_first_goal(%s,%s,%s,%s)",(rid,expected,text,link))
            saved = cur.fetchone()['saved_revision']
        result = self.snapshot()
        result['saved_revision'] = int(saved)
        return result
