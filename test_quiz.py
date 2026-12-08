import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

_tmp = tempfile.NamedTemporaryFile(prefix="quiztest-", suffix=".db", delete=False)
_tmp.close()
os.environ["QUIZ_DB_PATH"] = _tmp.name

import app as app_module
from app import DB_PATH, app, load_standby_settings, quiz_state, reload_rounds_from_db

class QuizShowTestCase(unittest.TestCase):
    def setUp(self):
        self.app = app.test_client()
        self.app.testing = True

    def test_participant_page(self):
        response = self.app.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Quiz Show', response.data)

    def test_quizmaster_page(self):
        response = self.app.get('/quizmaster')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Quizmaster Control Center', response.data)

    def test_state_endpoint(self):
        response = self.app.get('/api/state')
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn('mode', data)

    def test_advance_and_reveal_flow(self):
        # 1. Advance from standby to selfie QR slide
        res = self.app.post('/api/advance')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['state']['mode'], 'selfie_qr')
        self.assertIn('/submitselfie', data['state']['selfie_url'])

        # 2. Advance from selfie QR to Round 1 title slide
        res = self.app.post('/api/advance')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['state']['mode'], 'round_title')
        self.assertIn('round_name', data['state'])
        self.assertIn('round_theme', data['state'])

        # 3. Advance from round title slide stops title slide and displays Question 1
        res = self.app.post('/api/advance')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['state']['mode'], 'question')
        self.assertEqual(data['state']['question_number'], 1)
        self.assertFalse(data['state']['answer_revealed'])

        # 3. Reveal answer
        res = self.app.post('/api/reveal_answer')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['state']['answer_revealed'])
        self.assertTrue(len(data['state']['answer_text']) > 0)

        # 4. Advance to next question (Question 2)
        res = self.app.post('/api/advance')
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertFalse(data['state']['answer_revealed'])
        self.assertEqual(data['state']['question_number'], 2)

        # 5. Go back to previous question (Question 1)
        prev_res = self.app.post('/api/previous')
        self.assertEqual(prev_res.status_code, 200)
        prev_data = prev_res.get_json()
        self.assertTrue(prev_data['ok'])
        self.assertEqual(prev_data['state']['mode'], 'question')
        self.assertEqual(prev_data['state']['question_number'], 1)
        self.assertFalse(prev_data['state']['answer_revealed'])

        # 6. Go back from Question 1 to Round 1 title slide
        prev_res2 = self.app.post('/api/previous')
        self.assertEqual(prev_res2.status_code, 200)
        prev_data2 = prev_res2.get_json()
        self.assertTrue(prev_data2['ok'])
        self.assertEqual(prev_data2['state']['mode'], 'round_title')

        # 7. Go back from Round 1 title slide to selfie QR slide
        prev_res3 = self.app.post('/api/previous')
        self.assertEqual(prev_res3.status_code, 200)
        prev_data3 = prev_res3.get_json()
        self.assertTrue(prev_data3['ok'])
        self.assertEqual(prev_data3['state']['mode'], 'selfie_qr')

        # 8. Go back from selfie QR slide to standby
        prev_res4 = self.app.post('/api/previous')
        self.assertEqual(prev_res4.status_code, 200)
        prev_data4 = prev_res4.get_json()
        self.assertTrue(prev_data4['ok'])
        self.assertEqual(prev_data4['state']['mode'], 'idle')

    def test_round_title_slide_between_rounds_and_goto(self):
        # Reset quiz state first
        self.app.post('/api/reset')

        # Create two test rounds with questions
        r1_res = self.app.post('/api/rounds', data={'name': 'Round Alpha', 'bg_color': '#112233'})
        r1_id = r1_res.get_json()['round']['id']
        self.app.post(f'/api/rounds/{r1_id}/questions', json={'question': 'Q A1', 'answer': 'Ans A1'})

        r2_res = self.app.post('/api/rounds', data={'name': 'Round Beta', 'bg_color': '#445566'})
        r2_id = r2_res.get_json()['round']['id']
        self.app.post(f'/api/rounds/{r2_id}/questions', json={'question': 'Q B1', 'answer': 'Ans B1'})

        # Jump directly to Round Alpha Title Slide using /api/go_to with round_title: True
        rounds_list = self.app.get('/api/rounds').get_json()
        alpha_index = next(i for i, r in enumerate(rounds_list) if r['id'] == r1_id)
        beta_index = next(i for i, r in enumerate(rounds_list) if r['id'] == r2_id)

        goto_res = self.app.post('/api/go_to', json={'round_index': alpha_index, 'round_title': True})
        self.assertEqual(goto_res.status_code, 200)
        state = goto_res.get_json()['state']
        self.assertEqual(state['mode'], 'round_title')
        self.assertEqual(state['round_name'], 'Round Alpha')

        # Advance: stops title slide, shows Q A1
        adv1 = self.app.post('/api/advance')
        s1 = adv1.get_json()['state']
        self.assertEqual(s1['mode'], 'question')
        self.assertEqual(s1['question_text'], 'Q A1')

        # Advance past last question of Round Alpha: transitions to Round Beta Title Slide
        # Find if Round Alpha is right before Beta or advance directly to Alpha last question
        goto_alpha_q = self.app.post('/api/go_to', json={'round_index': beta_index - 1, 'question_index': len(rounds_list[beta_index - 1]['questions']) - 1})
        self.assertEqual(goto_alpha_q.status_code, 200)

        adv_to_beta = self.app.post('/api/advance')
        s_beta_title = adv_to_beta.get_json()['state']
        self.assertEqual(s_beta_title['mode'], 'round_title')
        self.assertEqual(s_beta_title['round_name'], rounds_list[beta_index]['name'])

        # Advance: stops Round Beta title slide, shows Round Beta Question 1
        adv_into_beta = self.app.post('/api/advance')
        s_beta_q = adv_into_beta.get_json()['state']
        self.assertEqual(s_beta_q['mode'], 'question')
        self.assertEqual(s_beta_q['question_number'], 1)

        # Previous from Round Beta Q1 returns to Round Beta title slide
        prev_to_title = self.app.post('/api/previous')
        s_back_title = prev_to_title.get_json()['state']
        self.assertEqual(s_back_title['mode'], 'round_title')
        self.assertEqual(s_back_title['round_name'], rounds_list[beta_index]['name'])

        # Clean up test rounds
        self.app.delete(f'/api/rounds/{r1_id}')
        self.app.delete(f'/api/rounds/{r2_id}')

    def test_create_and_delete_round(self):
        # Create round
        res = self.app.post('/api/rounds', data={
            'name': 'History Buffs',
            'bg_color': '#3a0ca3',
            'accent_color': '#f72585',
            'text_color': '#ffffff'
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        round_id = data['round']['id']

        # Add question to round
        q_res = self.app.post(f'/api/rounds/{round_id}/questions', json={
            'question': 'In what year was the Magna Carta signed?',
            'answer': '1215'
        })
        self.assertEqual(q_res.status_code, 200)
        q_data = q_res.get_json()
        self.assertTrue(q_data['ok'])

        # Delete round
        del_res = self.app.delete(f'/api/rounds/{round_id}')
        self.assertEqual(del_res.status_code, 200)

    def test_christmas_flag(self):
        # Toggle Christmas mode ON
        res = self.app.post('/api/christmas', json={'enabled': True})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['christmas_mode'])

        # Check in state
        s_res = self.app.get('/api/state')
        self.assertTrue(s_res.get_json()['christmas_mode'])

        # Toggle Christmas mode OFF
        res = self.app.post('/api/christmas', json={'enabled': False})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.get_json()['christmas_mode'])

    def test_standby_settings(self):
        # Update standby title and subtitle
        res = self.app.post('/api/settings/standby', data={
            'title': 'Christmas Special Trivia Night',
            'subtitle': 'Grab your eggnog and prepare your buzzers!'
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['standby']['title'], 'Christmas Special Trivia Night')

        # Check in state
        s_res = self.app.get('/api/state')
        state_data = s_res.get_json()
        self.assertEqual(state_data['standby']['title'], 'Christmas Special Trivia Night')
        self.assertEqual(state_data['standby']['subtitle'], 'Grab your eggnog and prepare your buzzers!')

        # And it is persisted in the database
        stored = load_standby_settings()
        self.assertEqual(stored['title'], 'Christmas Special Trivia Night')
        self.assertEqual(stored['subtitle'], 'Grab your eggnog and prepare your buzzers!')

    def test_standby_background_persistence(self):
        import io
        with patch.object(app_module, 'save_file', return_value='/static/uploads/welcome-bg.png'):
            res = self.app.post('/api/settings/standby', data={
                'background_image': (io.BytesIO(b'fake image'), 'welcome-bg.png')
            }, content_type='multipart/form-data')

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()['standby']['background_image'], '/static/uploads/welcome-bg.png')
        self.assertEqual(
            self.app.get('/api/state').get_json()['standby']['background_image'],
            '/static/uploads/welcome-bg.png'
        )
        self.assertEqual(load_standby_settings()['background_image'], '/static/uploads/welcome-bg.png')

        res = self.app.post('/api/settings/standby', data={'remove_background': 'true'})
        self.assertEqual(res.get_json()['standby']['background_image'], '')
        self.assertEqual(load_standby_settings()['background_image'], '')

    def test_import_csv_text(self):
        # Create a fresh round
        r_res = self.app.post('/api/rounds', data={'name': 'CSV Test Round'})
        round_id = r_res.get_json()['round']['id']

        csv_content = """question,answer
"What is the largest ocean on Earth?","Pacific Ocean"
"Who wrote 'Romeo and Juliet'?","William Shakespeare"
"What is the square root of 64?",8
"""
        res = self.app.post(f'/api/rounds/{round_id}/import_csv', data={
            'csv_text': csv_content,
            'replace': 'true'
        })
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['imported_count'], 3)
        self.assertEqual(data['total_questions'], 3)
        self.assertEqual(data['questions'][0]['question'], 'What is the largest ocean on Earth?')
        self.assertEqual(data['questions'][0]['answer'], 'Pacific Ocean')

    def test_import_csv_file(self):
        # Create a fresh round
        r_res = self.app.post('/api/rounds', data={'name': 'CSV File Round'})
        round_id = r_res.get_json()['round']['id']

        csv_bytes = b'question,answer\n"Capital of Canada?","Ottawa"\n"H2O is?","Water"\n'
        import io
        res = self.app.post(
            f'/api/rounds/{round_id}/import_csv',
            data={'file': (io.BytesIO(csv_bytes), 'trivia.csv')},
            content_type='multipart/form-data'
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['imported_count'], 2)
        self.assertEqual(data['questions'][0]['question'], 'Capital of Canada?')
        self.assertEqual(data['questions'][0]['answer'], 'Ottawa')

    def test_rounds_persist_in_sqlite(self):
        res = self.app.post('/api/rounds', data={
            'name': 'Persistence Round',
            'bg_color': '#111111',
            'accent_color': '#222222',
            'text_color': '#eeeeee',
        })
        self.assertEqual(res.status_code, 200)
        round_id = res.get_json()['round']['id']

        q_res = self.app.post(f'/api/rounds/{round_id}/questions', json={
            'question': 'Stored where?',
            'answer': 'SQLite'
        })
        self.assertEqual(q_res.status_code, 200)
        question_id = q_res.get_json()['question']['id']

        edit_round = self.app.put(f'/api/rounds/{round_id}', data={
            'name': 'Persistence Round Edited',
            'bg_color': '#111111',
            'accent_color': '#abcdef',
            'text_color': '#eeeeee',
        })
        self.assertTrue(edit_round.get_json()['ok'])

        edit_question = self.app.put(
            f'/api/rounds/{round_id}/questions/{question_id}',
            json={'question': 'Stored where now?', 'answer': 'quiz.db'}
        )
        self.assertTrue(edit_question.get_json()['ok'])

        order = [round_id] + [r['id'] for r in quiz_state['rounds'] if r['id'] != round_id]
        reorder = self.app.post('/api/rounds/reorder', json={'order': order})
        self.assertTrue(reorder.get_json()['ok'])

        # A new process is a restart: it must see the same rounds and questions.
        script = (
            "import json, os\n"
            f"os.environ['QUIZ_DB_PATH'] = {DB_PATH!r}\n"
            "import app as fresh\n"
            "rounds = fresh.load_rounds()\n"
            f"match = [r for r in rounds if r['id'] == {round_id!r}]\n"
            "assert rounds and rounds[0]['id'] == match[0]['id']\n"
            "print(json.dumps(match))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        import json
        match = json.loads(proc.stdout)
        self.assertEqual(len(match), 1)
        self.assertEqual(match[0]['name'], 'Persistence Round Edited')
        self.assertEqual(match[0]['accent_color'], '#abcdef')
        self.assertEqual(match[0]['questions'][0]['id'], question_id)
        self.assertEqual(match[0]['questions'][0]['question'], 'Stored where now?')
        self.assertEqual(match[0]['questions'][0]['answer'], 'quiz.db')

        conn = sqlite3.connect(DB_PATH)
        try:
            row = conn.execute(
                "SELECT answer FROM questions WHERE id = ?",
                (question_id,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0], 'quiz.db')

        quiz_state['rounds'] = []
        reload_rounds_from_db()
        restored = next(r for r in quiz_state['rounds'] if r['id'] == round_id)
        self.assertEqual(restored['questions'][0]['answer'], 'quiz.db')

        self.app.delete(f'/api/rounds/{round_id}/questions/{question_id}')
        quiz_state['rounds'] = []
        reload_rounds_from_db()
        restored = next(r for r in quiz_state['rounds'] if r['id'] == round_id)
        self.assertEqual(restored['questions'], [])

        self.app.delete(f'/api/rounds/{round_id}')
        quiz_state['rounds'] = []
        reload_rounds_from_db()
        self.assertFalse(any(r['id'] == round_id for r in quiz_state['rounds']))

    def test_reveal_mode_toggle(self):
        # Set explicitly to True
        res = self.app.post('/api/reveal_mode', json={'enabled': True})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertTrue(data['reveal_mode'])

        # Verify in state
        s_res = self.app.get('/api/state')
        self.assertTrue(s_res.get_json()['reveal_mode'])

        # Toggle (no body) flips it to False
        res = self.app.post('/api/reveal_mode', json={})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.get_json()['reveal_mode'])

    def test_teams_crud_and_scoring(self):
        # 1. Create a new team
        create_res = self.app.post('/api/teams', json={
            'name': 'Team Trivia Titans',
            'color': '#ff007f',
            'score': 5
        })
        self.assertEqual(create_res.status_code, 200)
        create_data = create_res.get_json()
        self.assertTrue(create_data['ok'])
        team = create_data['team']
        team_id = team['id']
        self.assertEqual(team['name'], 'Team Trivia Titans')
        self.assertEqual(team['color'], '#ff007f')
        self.assertEqual(team['score'], 5)

        # 2. Add points (+3)
        score_res = self.app.post(f'/api/teams/{team_id}/score', json={'delta': 3})
        self.assertEqual(score_res.status_code, 200)
        score_data = score_res.get_json()
        self.assertEqual(score_data['team']['score'], 8)
        self.assertEqual(score_data['last_score_action']['delta'], 3)

        # 3. Decrement points (-2)
        score_dec = self.app.post(f'/api/teams/{team_id}/score', json={'delta': -2})
        self.assertEqual(score_dec.status_code, 200)
        self.assertEqual(score_dec.get_json()['team']['score'], 6)

        # 3b. Undo last score change
        undo_res = self.app.post('/api/teams/undo_score')
        self.assertEqual(undo_res.status_code, 200)
        undo_data = undo_res.get_json()
        self.assertEqual(undo_data['team']['score'], 8)
        self.assertIsNone(undo_data['last_score_action'])
        undo_empty = self.app.post('/api/teams/undo_score')
        self.assertEqual(undo_empty.status_code, 400)

        # 4. Edit team name and color
        put_res = self.app.put(f'/api/teams/{team_id}', json={
            'name': 'Team Champions',
            'color': '#00ffcc',
            'score': 10
        })
        self.assertEqual(put_res.status_code, 200)
        updated = put_res.get_json()['team']
        self.assertEqual(updated['name'], 'Team Champions')
        self.assertEqual(updated['color'], '#00ffcc')
        self.assertEqual(updated['score'], 10)

        # 5. Check in /api/state
        state_res = self.app.get('/api/state')
        teams_in_state = state_res.get_json()['teams']
        self.assertTrue(any(t['id'] == team_id and t['score'] == 10 for t in teams_in_state))

        # 6. Reset all scores
        reset_res = self.app.post('/api/teams/reset_scores')
        self.assertEqual(reset_res.status_code, 200)
        for t in reset_res.get_json()['teams']:
            self.assertEqual(t['score'], 0)

        # 7. Delete team
        del_res = self.app.delete(f'/api/teams/{team_id}')
        self.assertEqual(del_res.status_code, 200)
        self.assertFalse(any(t['id'] == team_id for t in del_res.get_json()['teams']))

    def test_teams_and_scores_persist(self):
        import copy
        original = copy.deepcopy(quiz_state["teams"])
        try:
            create_res = self.app.post('/api/teams', json={
                'name': 'Reindeer Team', 'color': '#123456'
            })
            team_id = create_res.get_json()['team']['id']
            self.app.post(f'/api/teams/{team_id}/score', json={'delta': 7})

            loaded = app_module.load_teams()
            saved = next(t for t in loaded if t['id'] == team_id)
            self.assertEqual(saved['name'], 'Reindeer Team')
            self.assertEqual(saved['color'], '#123456')
            self.assertEqual(saved['score'], 7)

            quiz_state["teams"] = []
            restored = app_module.load_teams()
            quiz_state["teams"] = restored
            self.assertEqual(next(t for t in restored if t['id'] == team_id)['score'], 7)

            self.app.post('/api/teams/reset_scores')
            self.assertEqual(
                next(t for t in app_module.load_teams() if t['id'] == team_id)['score'], 0
            )

            self.app.delete(f'/api/teams/{team_id}')
            self.assertFalse(any(t['id'] == team_id for t in app_module.load_teams()))
        finally:
            quiz_state["teams"] = original
            app_module.persist_teams()

    def test_team_selfie_upload_and_results_payload(self):
        team_id = self.app.post('/api/teams', json={'name': 'Photo Winners', 'color': '#ff00aa'}).get_json()['team']['id']
        data = {
            'team_id': team_id,
            'file': (io.BytesIO(b'fake-image-bytes'), 'selfie.png')
        }
        resp = self.app.post('/api/teams/selfie', data=data, content_type='multipart/form-data')
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertTrue(payload['ok'])
        self.assertTrue(payload['team']['selfie_image'].startswith('/static/uploads/'))

        # Make this team the clear winner.
        for t in self.app.get('/api/state').get_json().get('teams', []):
            if t['id'] != team_id:
                self.app.put(f"/api/teams/{t['id']}", json={'score': 0})
        self.app.put(f'/api/teams/{team_id}', json={'score': 99})
        self.app.post('/api/show_results')  # show results mode
        state = self.app.get('/api/state').get_json()
        results = state['results']
        self.assertEqual(results['winners'], ['Photo Winners'])
        self.assertEqual(results['winner_teams'][0]['selfie_image'], payload['team']['selfie_image'])

        del_resp = self.app.delete(f'/api/teams/{team_id}/selfie')
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(del_resp.get_json()['team']['selfie_image'], '')
        self.app.post('/api/show_results')  # toggle back off


    def test_final_results_flow(self):
        # 1. Reset state
        self.app.post('/api/reset')
        self.app.post('/api/teams/reset_scores')

        # Add some scores to teams
        state = self.app.get('/api/state').get_json()
        teams = state.get('teams', [])
        if teams:
            t1_id = teams[0]['id']
            self.app.post(f'/api/teams/{t1_id}/score', json={'delta': 10})

        # 2. Toggle results via /api/show_results
        res = self.app.post('/api/show_results', json={'enabled': True})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['state']['mode'], 'results')
        results = data['state']['results']
        self.assertIn('teams_ranked', results)
        self.assertIn('winners', results)
        self.assertIn('best_rounds', results)
        self.assertIn('total_questions', results)

        # Verify state endpoint returns mode: results
        s_res = self.app.get('/api/state')
        self.assertEqual(s_res.get_json()['mode'], 'results')

        # 3. Previous from results goes back to the last question
        prev_res = self.app.post('/api/previous')
        self.assertEqual(prev_res.status_code, 200)
        self.assertEqual(prev_res.get_json()['state']['mode'], 'question')

        # 4. Advance from last question reaches results
        last_ri = len(quiz_state['rounds']) - 1
        last_qi = len(quiz_state['rounds'][last_ri]['questions']) - 1
        self.app.post('/api/go_to', json={'round_index': last_ri, 'question_index': last_qi})
        adv_res = self.app.post('/api/advance')
        self.assertEqual(adv_res.get_json()['state']['mode'], 'results')

        # 5. Reset clears results
        self.app.post('/api/reset')
        self.assertEqual(self.app.get('/api/state').get_json()['mode'], 'idle')

    def test_z_deleted_rounds_stay_deleted_after_reload(self):
        for rnd in list(quiz_state['rounds']):
            res = self.app.delete(f"/api/rounds/{rnd['id']}")
            self.assertEqual(res.status_code, 200)
        self.assertEqual(quiz_state['rounds'], [])

        quiz_state['rounds'] = [{
            'id': 'stale',
            'name': 'should not survive reload',
            'questions': [],
        }]
        reload_rounds_from_db()
        self.assertEqual(quiz_state['rounds'], [])

    def test_sound_test_endpoint_and_state(self):
        before = self.app.get('/api/state').get_json()['sound_test']
        res = self.app.post('/api/sound_test', json={'sound': 'drumroll'})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data['ok'])
        self.assertEqual(data['sound_test']['sound'], 'drumroll')
        self.assertEqual(data['sound_test']['id'], before['id'] + 1)

        state = self.app.get('/api/state').get_json()
        self.assertEqual(state['sound_test'], data['sound_test'])

        bad = self.app.post('/api/sound_test', json={'sound': 'unknown'})
        self.assertEqual(bad.status_code, 400)

    def test_participant_has_drumroll_and_sound_test_handling(self):
        html = self.app.get('/').get_data(as_text=True)
        self.assertIn('function playDrumroll()', html)
        self.assertIn('prepareAnswerReveal', html)
        self.assertIn('handleSoundTest', html)
        self.assertIn('sound-test-toast', html)
        self.assertIn('const fadeStart = 3400', html)
        self.assertIn('height + 40 - p.startY', html)
        self.assertIn('price-is-right-display', html)
        self.assertIn('function startPriceRoll()', html)
        self.assertIn("state.question_type === 'price_is_right'", html)

    def test_quizmaster_has_shortcuts_and_sound_check_ui(self):
        html = self.app.get('/quizmaster').get_data(as_text=True)
        self.assertIn('team-key-badge', html)
        self.assertIn("triggerSoundTest('drumroll')", html)
        self.assertIn("key === ','", html)
        self.assertIn("key === '.'", html)
        self.assertIn("key === ' ' || key === 'Spacebar'", html)
        self.assertIn('questionTypeSelect', html)
        self.assertIn('price_is_right', html)

    def test_price_is_right_question(self):
        round_res = self.app.post('/api/rounds', data={'name': 'Price Round'})
        round_id = round_res.get_json()['round']['id']
        q_res = self.app.post(f'/api/rounds/{round_id}/questions', json={
            'type': 'price_is_right',
            'question': 'Mystery gadget',
            'answer': '24.99',
            'image_url': '/static/uploads/gadget.png',
            'price': '24.99',
            'description': 'Mystery gadget',
        })
        q = q_res.get_json()['question']
        self.assertEqual(q['type'], 'price_is_right')
        self.assertEqual(q['price'], '24.99')
        self.assertEqual(q['answer'], '24.99')

        rounds_list = self.app.get('/api/rounds').get_json()
        r_index = next(i for i, r in enumerate(rounds_list) if r['id'] == round_id)
        state = self.app.post('/api/go_to', json={
            'round_index': r_index,
            'question_index': 0,
        }).get_json()['state']
        self.assertEqual(state['question_type'], 'price_is_right')
        self.assertEqual(state['question_image'], '/static/uploads/gadget.png')
        self.assertEqual(state['question_price'], '24.99')
        self.assertEqual(state['question_description'], 'Mystery gadget')

        revealed = self.app.post('/api/reveal_answer').get_json()['state']
        self.assertEqual(revealed['answer_text'], '24.99')
        self.app.delete(f'/api/rounds/{round_id}')


class HomeAssistantTestCase(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.client.testing = True
        self.client.post('/api/reset')
        while len(quiz_state['rounds']) < 2:
            res = self.client.post('/api/rounds', data={'name': 'HA Test Round'})
            round_id = res.get_json()['round']['id']
            self.client.post(
                f'/api/rounds/{round_id}/questions',
                json={'question': 'Question', 'answer': 'Answer'},
            )

    def test_round_title_event_fires_on_advance(self):
        # Advance from idle now shows selfie QR first, then round title.
        with patch.object(app_module, 'trigger_event') as trigger:
            res = self.client.post('/api/advance')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()['state']['mode'], 'selfie_qr')
        trigger.assert_not_called()
        with patch.object(app_module, 'trigger_event') as trigger:
            res = self.client.post('/api/advance')
        self.assertEqual(res.get_json()['state']['mode'], 'round_title')
        trigger.assert_called_once_with('round_title')

    def test_round_title_event_fires_on_goto(self):
        with patch.object(app_module, 'trigger_event') as trigger:
            self.client.post('/api/go_to', json={'round_index': 0, 'round_title': True})
        trigger.assert_called_once_with('round_title')

    def test_round_title_event_fires_on_next_round(self):
        rounds = quiz_state['rounds']
        self.client.post('/api/go_to', json={
            'round_index': 0,
            'question_index': len(rounds[0]['questions']) - 1,
        })
        with patch.object(app_module, 'trigger_event') as trigger:
            self.client.post('/api/advance')
        trigger.assert_called_once_with('round_title')

    def test_ha_button_endpoint_calls_configured_script(self):
        with patch.object(app_module, 'call_home_assistant_script', return_value=True) as call:
            res = self.client.post('/api/ha/script/green')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.get_json()['ok'])
        call.assert_called_once_with('green')

    def test_ha_button_endpoint_rejects_unknown_script(self):
        res = self.client.post('/api/ha/script/not_a_script')
        self.assertEqual(res.status_code, 404)
        self.assertFalse(res.get_json()['ok'])

    def test_ha_button_endpoint_reports_missing_config(self):
        with patch.object(app_module, 'call_home_assistant_script', return_value=False), \
             patch.object(app_module, 'home_assistant_configured', return_value=False):
            res = self.client.post('/api/ha/script/red')
        data = res.get_json()
        self.assertFalse(data['ok'])
        self.assertIn('not configured', data['error'])

    def test_resolve_script_accepts_keys_and_entity_ids(self):
        test_config = {
            'home_assistant': {'url': '', 'token': ''},
            'scripts': {'green': 'script.my_green'},
            'events': {},
        }
        with patch.object(app_module, 'ha_config', test_config):
            self.assertEqual(app_module.resolve_script('green'), 'script.my_green')
            self.assertEqual(app_module.resolve_script('script.direct'), 'script.direct')
            self.assertEqual(app_module.resolve_script('unknown'), '')

    def test_trigger_event_uses_mapped_script(self):
        test_config = {
            'home_assistant': {'url': '', 'token': ''},
            'scripts': {},
            'events': {'round_title': 'script.my_new_round'},
        }
        with patch.object(app_module, 'ha_config', test_config), \
             patch.object(app_module, 'call_home_assistant_script', return_value=True) as call:
            result = app_module.trigger_event('round_title')
        self.assertTrue(result)
        call.assert_called_once_with('script.my_new_round')

    def test_no_http_call_when_ha_not_configured(self):
        with patch.object(app_module, 'ha_config', {
            'home_assistant': {'url': '', 'token': ''},
            'scripts': {'green': 'script.green'},
            'events': {},
        }), patch.object(app_module.urllib.request, 'urlopen') as urlopen:
            self.assertFalse(app_module.call_home_assistant_script('green'))
        urlopen.assert_not_called()

    def test_script_call_posts_bearer_token_and_payload(self):
        test_config = {
            'home_assistant': {
                'url': 'http://ha.local:8123/',
                'token': 'test-token',
                'timeout_seconds': 2,
            },
            'scripts': {'green': 'script.christmas_quiz_green'},
            'events': {},
        }
        with patch.object(app_module, 'ha_config', test_config), \
             patch.object(app_module.urllib.request, 'urlopen') as urlopen:
            urlopen.return_value.__enter__.return_value.status = 200
            result = app_module.call_home_assistant_script('green')

        self.assertTrue(result)
        req = urlopen.call_args.args[0]
        self.assertEqual(req.full_url, 'http://ha.local:8123/api/services/script/turn_on')
        self.assertEqual(
            json.loads(req.data.decode('utf-8')),
            {'entity_id': 'script.christmas_quiz_green'},
        )
        self.assertEqual(req.headers['Authorization'], 'Bearer test-token')
        self.assertEqual(urlopen.call_args.kwargs['timeout'], 2)


def tearDownModule():
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(_tmp.name + suffix)
        except OSError:
            pass


if __name__ == '__main__':
    unittest.main()