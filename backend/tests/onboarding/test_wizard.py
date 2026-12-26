"""Wizard state machine: validation per step, persistence, resumability, privacy ack, schedule gate, tiers, 'Other'."""
from __future__ import annotations

import pytest

from contracts.models import ProfileUpdate, TaskKind, WizardState
from jhp.onboarding.privacy import PRIVACY_VERSION
from jhp.onboarding.wizard import WizardBlocked, WizardInvalid

from .conftest import CANARY_KEY

PRIVACY = {"acknowledged": True, "version": PRIVACY_VERSION}


def state(step=0, completed=(), **data) -> WizardState:
    return WizardState(step=step, completed_steps=list(completed), data=data)


# ----------------------------------------------------------------------------- step 0: privacy


def test_initial_state_is_step_zero_and_empty(h):
    s = h.service.get_state()
    assert (s.step, s.completed_steps, s.data) == (0, [], {})


def test_privacy_ack_is_stored_with_version_and_server_time(h):
    saved = h.service.put_state(state(0, [0], privacy=PRIVACY))
    settings = h.settings.get()
    assert settings.privacy_ack_version == PRIVACY_VERSION
    assert settings.ack_at is not None and settings.ack_at.year == 2026
    assert saved.completed_steps == [0]


def test_privacy_ack_required_to_move_past_step_zero(h):
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(1))
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(0, [1], ai={"provider": "anthropic"}))
    assert h.settings.get().privacy_ack_version is None


def test_privacy_version_must_match_the_current_notice(h):
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(0, [0], privacy={"acknowledged": True, "version": "1999-01-01.1"}))


def test_privacy_unticked_is_invalid(h):
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(0, [0], privacy={"acknowledged": False, "version": PRIVACY_VERSION}))


def test_privacy_acknowledgement_time_is_not_client_settable(h):
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(0, [0], privacy={**PRIVACY, "ack_at": "2020-01-01T00:00:00Z"}))


def test_privacy_ack_required_before_any_outbound_task(h):
    with pytest.raises(WizardBlocked) as err:
        h.service.queue_ai_test()
    assert "privacy_not_acknowledged" in err.value.reasons
    with pytest.raises(WizardBlocked):
        h.service.queue_apollo_test()
    assert h.tasks.tasks == []


# ----------------------------------------------------------------------------- step 1: AI provider and key


def test_ai_step_stores_provider_choice_and_resets_status(h):
    h.acknowledge()
    h.ai_ok()
    h.service.put_state(state(1, [0], privacy=PRIVACY, ai={"provider": "gemini", "quality_opus": False}))
    ai = h.settings.get().ai
    assert ai.provider == "gemini" and ai.status == "untested"


def test_ai_step_keeps_ok_status_when_provider_unchanged(h):
    h.acknowledge()
    h.ai_ok()
    h.service.put_state(state(1, [0], privacy=PRIVACY, ai={"provider": "anthropic", "quality_opus": True}))
    ai = h.settings.get().ai
    assert ai.status == "ok" and ai.quality_opus is True


def test_ai_step_cannot_set_status_or_key(h):
    h.acknowledge()
    for extra in ({"status": "ok"}, {"api_key": CANARY_KEY}, {"key": CANARY_KEY}):
        with pytest.raises(WizardInvalid):
            h.service.put_state(state(1, [0], privacy=PRIVACY, ai={"provider": "anthropic", **extra}))
    assert h.settings.get().ai.status == "untested"


def test_ai_step_is_complete_only_after_the_key_test_is_ok(h):
    h.acknowledge()
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(2, [0, 1], privacy=PRIVACY, ai={"provider": "anthropic"}))
    h.ai_ok()
    saved = h.service.put_state(state(2, [0, 1], privacy=PRIVACY, ai={"provider": "anthropic"}))
    assert saved.completed_steps == [0, 1]


def test_ai_test_queues_a_task_without_the_key(h):
    h.acknowledge()
    task_id = h.service.queue_ai_test()
    (queued_id, kind, payload), = h.tasks.tasks
    assert (queued_id, kind) == (task_id, TaskKind.TEST_AI_KEY)
    assert payload == {"provider": "anthropic"}
    assert CANARY_KEY not in repr(h.tasks.tasks)
    assert h.service.get_state().data["tasks"]["test_ai"] == task_id


def test_ai_test_needs_a_saved_key_except_for_ollama(h):
    h.acknowledge()
    h.secrets.delete("ai:anthropic")
    with pytest.raises(WizardBlocked) as err:
        h.service.queue_ai_test()
    assert err.value.reasons == ["no_key_saved"]
    h.service.put_state(state(1, [0], privacy=PRIVACY, ai={"provider": "ollama"}))
    h.service.queue_ai_test()
    assert h.tasks.kinds() == [TaskKind.TEST_AI_KEY]


def test_claude_cli_provider_needs_the_bridge_token_not_an_api_key(h):
    h.acknowledge()
    h.service.put_state(state(1, [0], privacy=PRIVACY, ai={"provider": "claude_cli"}))
    with pytest.raises(WizardBlocked) as err:
        h.service.queue_ai_test()
    assert err.value.reasons == ["no_key_saved"]
    h.secrets.put("claude_bridge_token", "jhpcb_test-token-canary-not-a-secret")
    h.service.queue_ai_test()
    assert h.tasks.tasks[-1][2] == {"provider": "claude_cli"}


# ----------------------------------------------------------------------------- step 2: Apollo (optional)


def test_apollo_is_skippable_and_never_enabled_by_skipping(h):
    h.acknowledge()
    h.ai_ok()
    h.service.put_state(state(3, [0, 1, 2], privacy=PRIVACY, ai={"provider": "anthropic"}, apollo={"skipped": True}))
    assert h.settings.get().apollo.enabled is False


def test_apollo_enabled_only_with_a_saved_key_and_caps_are_bounded(h):
    h.acknowledge()
    h.ai_ok()
    with pytest.raises(WizardInvalid):  # not skipped but no key
        h.service.put_state(state(3, [0, 1, 2], privacy=PRIVACY, ai={"provider": "anthropic"}, apollo={"skipped": False}))
    h.secrets.put("apollo", "apollo-canary-key-0000")
    h.service.put_state(
        state(3, [0, 1, 2], privacy=PRIVACY, ai={"provider": "anthropic"}, apollo={"skipped": False, "credits_per_run": 4})
    )
    apollo = h.settings.get().apollo
    assert apollo.enabled is True and apollo.credits_per_run == 4
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(2, [0], privacy=PRIVACY, apollo={"skipped": False, "credits_per_run": 11}))


def test_apollo_test_is_a_task_and_never_spends_credits_itself(h):
    h.acknowledge()
    h.secrets.put("apollo", "apollo-canary-key-0000")
    task_id = h.service.queue_apollo_test()
    assert h.tasks.tasks == [(task_id, TaskKind.TEST_APOLLO, {})]
    assert h.settings.get().apollo.enabled is False


def test_apollo_test_needs_a_saved_key(h):
    h.acknowledge()
    with pytest.raises(WizardBlocked) as err:
        h.service.queue_apollo_test()
    assert err.value.reasons == ["no_key_saved"]


# ----------------------------------------------------------------------------- step 4: hunt, templates, 'Other'


def _upto_hunt(h):
    h.acknowledge()
    h.ai_ok()
    return dict(privacy=PRIVACY, ai={"provider": "anthropic"}, apollo={"skipped": True}, cv={"choice": "skipped"})


def test_hunt_step_needs_targets_in_the_profile(h):
    base = _upto_hunt(h)
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(4, [0, 1, 2, 3, 4], **base, hunt={"template_id": "ai-ml"}))
    h.profiles.update(ProfileUpdate(template_id="ai-ml", target_titles=["ML Engineer"], target_locations=["Dubai"]))
    saved = h.service.put_state(state(4, [0, 1, 2, 3, 4], **base, hunt={"template_id": "ai-ml"}))
    assert 4 in saved.completed_steps


def test_hunt_template_must_exist(h):
    base = _upto_hunt(h)
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt={"template_id": "astronaut"}))


def test_other_template_queues_a_proposal_and_never_applies_it(h):
    base = _upto_hunt(h)
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt={"template_id": "other", "other_description": "Supply chain analyst"}))
    assert h.tasks.kinds() == [TaskKind.PROPOSE_TEMPLATE]
    assert h.tasks.tasks[0][2] == {"description": "Supply chain analyst"}
    assert h.profiles.get().target_titles == []  # nothing applied


def test_other_template_requires_confirm(h):
    base = _upto_hunt(h)
    h.profiles.update(ProfileUpdate(template_id="other", target_titles=["Supply Chain Analyst"], target_locations=["Dubai"]))
    hunt = {"template_id": "other", "other_description": "Supply chain analyst"}
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt=hunt))
    h.service.store_proposal({"name": "Supply chain", "target_titles": ["Supply Chain Analyst"], "role_families": [],
                              "include_keywords": [], "exclude_keywords": [], "rationale": "r"})
    with pytest.raises(WizardInvalid):  # proposal present but not confirmed
        h.service.put_state(state(4, [0, 1, 2, 3, 4], **base, hunt=hunt))
    saved = h.service.put_state(state(4, [0, 1, 2, 3, 4], **base, hunt={**hunt, "proposal_confirmed": True}))
    assert 4 in saved.completed_steps


def test_other_template_without_any_proposal_cannot_complete(h):
    base = _upto_hunt(h)
    h.profiles.update(ProfileUpdate(template_id="other", target_titles=["x"], target_locations=["y"]))
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(4, [0, 1, 2, 3, 4], **base,
                                  hunt={"template_id": "other", "other_description": "d", "proposal_confirmed": True}))


def test_proposal_is_reasked_only_when_the_description_changes(h):
    base = _upto_hunt(h)
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt={"template_id": "other", "other_description": "A role"}))
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt={"template_id": "other", "other_description": "A role"}))
    assert len(h.tasks.tasks) == 1
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt={"template_id": "other", "other_description": "A different role"}))
    assert len(h.tasks.tasks) == 2


OTHER = {"template_id": "other", "other_description": "A role"}


def _asked_once(h, status):
    base = _upto_hunt(h)
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt=OTHER))
    h.tasks.statuses[1] = status
    return base


def test_a_failed_proposal_can_be_asked_again_with_the_same_text(h):
    base = _asked_once(h, "failed")
    saved = h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt=OTHER))
    assert h.tasks.kinds() == [TaskKind.PROPOSE_TEMPLATE] * 2 and saved.data["tasks"]["propose_template"] == 2
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt=OTHER))  # the retry is queued: no third call
    assert len(h.tasks.tasks) == 2


@pytest.mark.parametrize("status", ["queued", "running", "succeeded"])
def test_only_a_failed_proposal_is_asked_again(h, status):
    base = _asked_once(h, status)
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt=OTHER))
    assert len(h.tasks.tasks) == 1


def test_saving_another_step_or_a_confirmed_proposal_never_repeats_a_failed_ai_call(h):
    base = _asked_once(h, "failed")
    h.service.put_state(state(3, [0, 1, 2, 3], **base, hunt=OTHER))
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt={**OTHER, "proposal_confirmed": True}))
    assert len(h.tasks.tasks) == 1


def test_a_failed_proposal_does_not_block_saving_a_new_ai_provider(h):
    base = _asked_once(h, "failed")
    h.settings.update_section("ai", {"status": "untested"})
    saved = h.service.put_state(state(1, [0], **base, hunt=OTHER))
    assert saved.step == 1 and len(h.tasks.tasks) == 1


def test_store_proposal_validates_and_resets_confirmation(h):
    base = _upto_hunt(h)
    hunt = {"template_id": "other", "other_description": "d", "proposal_confirmed": True}
    h.service.put_state(state(4, [0, 1, 2, 3], **base, hunt=hunt))
    with pytest.raises(WizardInvalid):
        h.service.store_proposal({"name": "x"})  # incomplete model output is rejected, not stored
    h.service.store_proposal({"name": "S", "target_titles": ["T"], "role_families": [], "include_keywords": [],
                              "exclude_keywords": [], "rationale": "r"})
    data = h.service.get_state().data
    assert data["proposal"]["name"] == "S"
    assert data["hunt"]["proposal_confirmed"] is False


# ----------------------------------------------------------------------------- step 5, 9: schedule gate


def _upto_schedule(h):
    h.ready_for_schedule()
    return dict(
        privacy=PRIVACY, ai={"provider": "anthropic"}, apollo={"skipped": True}, cv={"choice": "skipped"},
        hunt={"template_id": "ai-ml"},
        schedule={"slot_times": ["09:30", "17:30"], "tz": "Asia/Dubai", "catch_up_window_h": 12},
        sources={"disabled_seed_ids": [], "tiers": {}},
    )


def test_schedule_step_validates_times_and_zone(h):
    base = _upto_schedule(h)
    for bad in ({"slot_times": ["25:00"]}, {"slot_times": []}, {"tz": "Not/AZone-"}, {"slot_times": ["09:30"] * 9}):
        with pytest.raises(WizardInvalid):
            h.service.put_state(state(5, [0, 1, 2, 3, 4, 5], **{**base, "schedule": {**base["schedule"], **bad}}))


def test_schedule_gate_blocks_enabling_without_ai_ok(h):
    base = _upto_schedule(h)
    h.settings.update_section("ai", {"status": "untested"})
    with pytest.raises(WizardBlocked) as err:
        h.service.put_state(state(9, [0, 4, 5, 6], **base, enable={"enable_schedule": True}))
    assert "ai_key_not_ok" in err.value.reasons
    assert h.schedule.applied == []


def test_schedule_gate_blocks_enabling_without_confirmed_facts(h):
    base = _upto_schedule(h)
    h.facts.confirmed = 0
    with pytest.raises(WizardBlocked) as err:
        h.service.put_state(state(9, [0, 1, 2, 3, 4, 5, 6], **base, enable={"enable_schedule": True}))
    assert err.value.reasons == ["no_confirmed_facts"]
    assert h.schedule.applied == []


def test_schedule_enabled_through_the_port_when_every_condition_holds(h):
    base = _upto_schedule(h)
    saved = h.service.put_state(state(9, [0, 1, 2, 3, 4, 5, 6, 9], **base, enable={"enable_schedule": True}))
    (applied,) = h.schedule.applied
    assert applied.enabled is True and applied.tz == "Asia/Dubai" and applied.slot_times == ["09:30", "17:30"]
    assert 9 in saved.completed_steps


def test_a_schedule_that_is_already_on_does_not_block_changing_the_ai_provider(h):
    base = _upto_schedule(h)
    gemini, on = {**base, "ai": {"provider": "gemini"}}, {"enable_schedule": True}
    h.service.put_state(state(9, [0, 1, 2, 3, 4, 5, 6, 9], **base, enable=on))
    h.service.put_state(state(1, [0, 2, 3, 4, 5, 6, 9], **gemini, enable=on))
    assert h.settings.get().ai.provider == "gemini" and h.settings.get().ai.status == "untested"
    assert h.schedule.applied[-1].enabled is True
    # Once it is off, switching it on again goes through the gate.
    h.service.put_state(state(1, [0, 2, 3, 4, 5, 6, 9], **gemini, enable={"enable_schedule": False}))
    with pytest.raises(WizardBlocked):
        h.service.put_state(state(1, [0, 2, 3, 4, 5, 6, 9], **gemini, enable=on))


def test_schedule_can_be_left_off_and_is_then_applied_disabled(h):
    base = _upto_schedule(h)
    h.service.put_state(state(9, [0, 1, 2, 3, 4, 5, 6], **base, enable={"enable_schedule": False}))
    assert h.schedule.applied[-1].enabled is False


# ----------------------------------------------------------------------------- step 6: sources and tiers


def test_tiers_default_off(h):
    s = h.settings.get().sources_tiers
    assert (s.t0, s.t1) == (True, True)
    assert (s.t2, s.t3, s.t4) == (False, False, False)


def test_enabling_a_risky_tier_needs_the_tos_acknowledgement(h):
    base = _upto_schedule(h)
    sources = {"disabled_seed_ids": [], "tiers": {"t2": True}}
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(6, [0, 1, 2, 3, 4, 5, 6], **{**base, "sources": sources}))
    sources = {**sources, "tos_acknowledged": ["t2"]}
    h.service.put_state(state(6, [0, 1, 2, 3, 4, 5, 6], **{**base, "sources": sources}))
    assert h.settings.get().sources_tiers.t2 is True and h.settings.get().sources_tiers.t3 is False


def test_tier_acknowledgement_for_another_tier_does_not_cover_this_one(h):
    base = _upto_schedule(h)
    sources = {"disabled_seed_ids": [], "tiers": {"t3": True}, "tos_acknowledged": ["t2"]}
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(6, [0, 1, 2, 3, 4, 5, 6], **{**base, "sources": sources}))


def test_turning_a_tier_off_again_is_saved(h):
    base = _upto_schedule(h)
    on = {"disabled_seed_ids": [], "tiers": {"t4": True}, "tos_acknowledged": ["t4"]}
    h.service.put_state(state(6, [0, 1, 2, 3, 4, 5, 6], **{**base, "sources": on}))
    h.service.put_state(state(6, [0, 1, 2, 3, 4, 5, 6], **{**base, "sources": {"disabled_seed_ids": [], "tiers": {}}}))
    assert h.settings.get().sources_tiers.t4 is False


def test_seed_toggles_must_name_real_seed_entries(h):
    base = _upto_schedule(h)
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(6, [0, 1, 2, 3, 4, 5, 6], **{**base, "sources": {"disabled_seed_ids": ["uae/nonexistent"]}}))
    ok = {"disabled_seed_ids": ["uae/example-bank"]}
    saved = h.service.put_state(state(6, [0, 1, 2, 3, 4, 5, 6], **{**base, "sources": ok}))
    assert saved.data["sources"]["disabled_seed_ids"] == ["uae/example-bank"]


def test_seed_summary_reads_through_the_loader(h):
    summary = h.service.seed_summary()
    assert summary == {"total": 3, "agencies": 1, "by_ats": {"workday": 1, "greenhouse": 1, "lever": 1}}


# ----------------------------------------------------------------------------- resumability and shape rules


def test_resumable_returns_exactly_what_was_saved(h):
    base = _upto_schedule(h)
    sent = state(6, [0, 1, 2, 3, 4, 5, 6], **base)
    h.service.put_state(sent)
    resumed = h.service.get_state()
    assert resumed.step == 6 and resumed.completed_steps == [0, 1, 2, 3, 4, 5, 6]
    assert resumed.data["schedule"]["tz"] == "Asia/Dubai"


def test_resumable_state_survives_a_new_service_instance(h):
    from jhp.onboarding.wizard import WizardService

    h.service.put_state(state(0, [0], privacy=PRIVACY))
    twin = WizardService(
        settings=h.settings, profiles=h.profiles, secrets=h.secrets, tasks=h.tasks, schedule=h.schedule,
        facts=h.facts, seed=h.seed, clock=h.service.clock,
    )
    assert twin.get_state().completed_steps == [0]


def test_cannot_jump_ahead_of_the_first_unfinished_step(h):
    h.acknowledge()
    h.service.put_state(state(0, [0], privacy=PRIVACY))
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(5, [0], privacy=PRIVACY))
    h.service.put_state(state(1, [0], privacy=PRIVACY))


def test_unknown_data_keys_are_rejected(h):
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(0, [], privacy=PRIVACY, backdoor={"x": 1}))


def test_server_owned_keys_from_the_client_are_ignored(h):
    h.acknowledge()
    h.service.queue_ai_test()
    sent = state(0, [0], privacy=PRIVACY, tasks={"test_ai": 999}, proposal={"name": "evil"})
    saved = h.service.put_state(sent)
    assert saved.data["tasks"]["test_ai"] == 1
    assert "proposal" not in saved.data


def test_completed_steps_are_deduplicated_and_sorted(h):
    saved = h.service.put_state(state(0, [0, 0], privacy=PRIVACY))
    assert saved.completed_steps == [0]


def test_optional_steps_can_be_skipped_but_ai_cannot(h):
    h.acknowledge()
    with pytest.raises(WizardInvalid):
        h.service.put_state(state(2, [0, 1], privacy=PRIVACY, ai={"provider": "anthropic"}))  # ai not ok yet
    h.ai_ok()
    base = dict(privacy=PRIVACY, ai={"provider": "anthropic"}, apollo={"skipped": True}, cv={"choice": "skipped"},
                gmail={"choice": "skipped"}, boards={"choice": "skipped"})
    saved = h.service.put_state(state(4, [0, 1, 2, 3], **base))
    assert saved.completed_steps == [0, 1, 2, 3]


# ----------------------------------------------------------------------------- the key is never echoed


def test_state_and_errors_never_contain_the_key(h):
    h.acknowledge()
    try:
        h.service.put_state(state(1, [0], privacy=PRIVACY, ai={"provider": "anthropic", "api_key": CANARY_KEY}))
    except WizardInvalid as exc:
        assert CANARY_KEY not in repr(exc.errors) and CANARY_KEY not in str(exc)
    else:  # pragma: no cover
        pytest.fail("a key in wizard data must be rejected")
    assert CANARY_KEY not in h.service.get_state().model_dump_json()
    assert CANARY_KEY not in repr(h.settings.state)
