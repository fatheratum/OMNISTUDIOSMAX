"""
OMNISTUDIOSMAX :: PROMPT COMPILER
Assembles every layer into the final string the diffusion backend receives.

Layer order is fixed and deliberate — most diffusion backends weight early
tokens heaviest, so identity leads, then subject, then optics, then color,
then temporal state. Reordering these degrades character consistency.

  [SOUL ID] [SUBJECT/BEAT] [FRAMING] [LENS OPTICS] [SOUL HEX GRADE]
  [MOTION STATE] [QUALITY FLOOR]

No network. No dependencies.
"""

QUALITY = ("shot on ARRI ALEXA, 4K cinema capture, sharp critical focus on the "
           "subject, natural film grain, no text, no watermark, no logo")

NEGATIVE = ("blurry, low resolution, jpeg artifacts, watermark, signature, text, "
            "extra fingers, deformed hands, mutated limbs, distorted face, "
            "plastic skin, oversaturated, flat lighting, cgi render, "
            "video game screenshot, cartoon, anime")


def compile_shot(plan, shot, frame_row=None):
    """
    Build the prompt for one shot. Pass frame_row from the Motion Engine's
    frame table to bake in that specific keyframe's temporal state.
    """
    parts = []

    if plan.soul:
        parts.append(plan.soul.to_prompt())

    subject = shot["intent"]
    if plan.concept and plan.concept.lower() not in subject.lower():
        subject = "%s — %s" % (subject, plan.concept)
    parts.append(subject)

    parts.append(shot["framing"])
    parts.append(shot["lens"].to_prompt())
    parts.append(plan.grade.to_prompt())

    if frame_row is not None:
        m = shot["motion"].motion_prompt(frame_row)
        if m:
            parts.append(m)
    else:
        parts.append(shot["lens"].movement_desc)

    parts.append(QUALITY)
    return ", ".join(p.strip().rstrip(",") for p in parts if p and p.strip())


def compile_plan(plan):
    """Fill every shot's .prompt in place and return the plan."""
    for s in plan.shots:
        s["prompt"] = compile_shot(plan, s)
    return plan


def compile_keyframes(plan, shot):
    """
    Every keyframe of one shot, each with its own temporal state and its own
    seed. Seeds stay inside the character's identity basin.
    """
    import soul_id
    out = []
    for row in shot["motion"].keyframes():
        out.append({
            "frame": row["frame"],
            "t": row["t"],
            "seed": soul_id.shot_seed(plan.soul, shot["index"] * 1000 + row["frame"]),
            "prompt": compile_shot(plan, shot, row),
            "negative": NEGATIVE,
        })
    return out


def compile_all_keyframes(plan):
    jobs = []
    for s in plan.shots:
        for k in compile_keyframes(plan, s):
            k["shot"] = s["index"]
            jobs.append(k)
    return jobs


if __name__ == "__main__":
    import reasoning, soul_id
    soul_id.REGISTRY = "/tmp/souls_demo.json"
    soul_id.register("NARU-ATUM", age="ageless",
                     face="sharp jaw, vertical scar over left brow",
                     eyes="matte black sclera", wardrobe="charcoal ceremonial coat")
    p = reasoning.plan("a drowned cathedral city, the last archivist walks the flooded nave",
                       duration=12, fps=24, mood="cosmic", character="NARU-ATUM")
    compile_plan(p)
    print(p.shots[4]["prompt"][:640])
    print("\n--- keyframe jobs for shot 5 ---")
    for k in compile_keyframes(p, p.shots[4])[:3]:
        print("f%-3d seed=%-11d %s" % (k["frame"], k["seed"], k["prompt"][-120:]))
    print("\ntotal diffusion jobs:", len(compile_all_keyframes(p)))
