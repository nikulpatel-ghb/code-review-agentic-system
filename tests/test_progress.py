from unittest.mock import patch

from code_review_agent.dashboard import ReviewJob, normalize_state
from code_review_agent.models import AgentRun, AgentStep, ReviewState


def test_phase_completion_uses_monotonic_clock_and_stops_prior_phase():
    state = ReviewState(repository='fixture/repo')
    state._track_steps = True
    with patch('code_review_agent.models.perf_counter', return_value=10):
        state.event('intake.started')
    run = state.agent_runs[0]
    run.steps[0]._clock_started = 10
    with patch('code_review_agent.models.perf_counter', return_value=15), \
         patch('code_review_agent.models.time', return_value=900000):
        state.event('intake.completed')
    assert run.steps[0].status == 'completed'
    assert run.steps[0].duration_ms == 5000
    state.event('inventory.started')
    run.steps[-1]._clock_started = 16
    with patch('code_review_agent.models.perf_counter', return_value=20):
        state.event('read.started')
    assert [step.status for step in run.steps] == ['completed', 'completed', 'running']
    assert run.steps[1].duration_ms == 4000


def test_worker_snapshot_samples_monotonic_elapsed_without_accumulating_poll_time():
    job = ReviewJob('https://github.com/fixture/repo', {'max_files': 1, 'max_file_bytes': 1000, 'max_total_bytes': 10000})
    job.state['agent_runs'] = [{'agent_name': 'N-ORCHESTRATOR', 'steps': [
        {'label': 'Pin snapshot', 'status': 'running', 'duration_ms': 2000, 'started_at': -999999}]}]
    job.updated_at = 10
    with patch('code_review_agent.dashboard.perf_counter', return_value=13):
        first = normalize_state(job.snapshot()[0])
        second = normalize_state(job.snapshot()[0])
    assert first['agent_runs'][0]['steps'][0]['live_elapsed_ms'] == 5000
    assert second['agent_runs'][0]['steps'][0]['live_elapsed_ms'] == 5000
    assert 'live_elapsed_ms' not in job.state['agent_runs'][0]['steps'][0]
    job.state['agent_runs'][0]['steps'][0].update(status='completed', duration_ms=5100)
    job.running = False
    assert job.snapshot()[0]['agent_runs'][0]['steps'][0]['duration_ms'] == 5100


def test_static_review_snapshots_close_pin_before_read_and_do_not_call_optional_apis():
    from code_review_agent.runtime import ReviewRuntime
    class Repository:
        def resolve_snapshot(self): return {'repository':'fixture/repo', 'branch':'main', 'commit_sha':'a'*40}
        def tree(self, sha): return {'tree':[{'path':'example.py','type':'blob','size':20}], 'truncated':False}
        def read_file(self, *args): return 'def f():\n    return 1\n'
    snapshots=[]
    with patch('code_review_agent.runtime.GitHubRepository', return_value=Repository()), \
         patch('code_review_agent.runtime.create_model') as model, \
         patch('code_review_agent.runtime.HostedReviewMemory') as memory:
        state=ReviewRuntime().run('https://github.com/fixture/repo', on_progress=snapshots.append)
    model.assert_not_called()
    memory.assert_not_called()
    for snapshot in snapshots:
        orchestrator=next((run for run in snapshot['agent_runs'] if run['agent_name']=='N-ORCHESTRATOR'),None)
        if orchestrator:
            assert sum(step['status']=='running' for step in orchestrator['steps']) <= 1
            if any(step['label']=='Read sources' for step in orchestrator['steps']):
                assert next(step for step in orchestrator['steps'] if step['label']=='Pin snapshot')['status']=='completed'
    assert not any(step.status=='running' for run in state.agent_runs for step in run.steps)
