"""Body movement and choreographed sequence skills."""
from . import skill
from ..movement import sequences


@skill("move",
       "Move your physical body. Use when asked to walk, turn, sidestep/"
       "strafe, pose or stand straight.",
       {"type": "object", "properties": {
           "action": {"type": "string",
                      "enum": ["step_forward", "turn_left", "turn_right",
                               "strafe_left", "strafe_right", "pose",
                               "neutral"]},
           "repeat": {"type": "integer", "minimum": 1, "maximum": 10, "default": 1},
       }, "required": ["action"]})
def move(ctx, action, repeat=1):
    if ctx.gaits is None:
        return "error: no servo hardware attached"
    if ctx.gaits.stopped and action != "neutral":   # neutral = recovery
        return ("error: emergency stop engaged - TARS has fallen and the leg "
                "servos are relaxed. Set it upright, then send 'neutral'.")
    for _ in range(int(repeat)):
        getattr(ctx.gaits, action)()
    return f"ok: executed {action} x{repeat}"


@skill("perform",
       "Perform a named choreographed movement sequence (greet, wiggle, patrol, "
       "or any custom one). Use when asked to dance, greet, patrol or show off.",
       {"type": "object", "properties": {"name": {"type": "string"}},
        "required": ["name"]})
def perform(ctx, name):
    if ctx.gaits is None:
        return "error: no servo hardware attached"
    if ctx.gaits.stopped:
        return "error: emergency stop engaged - set TARS upright, then move 'neutral'"
    return sequences.perform(name, ctx.gaits)
