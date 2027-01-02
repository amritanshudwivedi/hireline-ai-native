package com.hireline.core.port;

import java.util.List;
import java.util.Map;
import java.util.Optional;

import com.hireline.core.candidate.Stage;
import com.hireline.core.candidate.StageEvent;
import com.hireline.core.pipeline.Funnel;

/** Append-only audit of stage moves (design rule 4). */
public interface StageEventRepository {

    void record(StageEvent event);

    /** Oldest first. */
    List<StageEvent.Logged> findByCandidate(long candidateId);

    /** Every move of everyone on the goal, by candidate id, oldest first; someone with no history is left out. */
    Map<Long, List<Funnel.Move>> movesByGoal(long goalId);

    /** For a rejected candidate: the stage of their latest rejection's from_stage, to undo it. */
    Optional<Stage> rejectedFrom(long candidateId);
}
