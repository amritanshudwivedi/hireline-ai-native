package com.hireline.app.candidate;

import java.util.List;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import com.hireline.app.work.BackgroundWork;
import com.hireline.app.work.PickUpDroppedWork;
import com.hireline.core.port.CandidateRepository;

/**
 * Finishes screening work that a stopped copy of the app dropped ({@link PickUpDroppedWork}): candidates left "reading"
 * and candidates without a score against the current approved profile, except those this copy is working on itself.
 * ScreenCandidate only asks the AI for missing criteria, so up-to-date facts cost nothing to re-score.
 *
 * <p>FAILED candidates are left alone: a failure is often permanent (bad key, provider down), and retrying
 * on every restart would spend money in a loop. Approving a new profile version retries them.
 */
@Component
public class CatchUpScreening {

    private static final Logger log = LoggerFactory.getLogger(CatchUpScreening.class);

    private final CandidateRepository candidates;
    private final ScreenCandidate screener;
    private final BackgroundWork work;

    public CatchUpScreening(CandidateRepository candidates, ScreenCandidate screener, BackgroundWork work) {
        this.work = work;
        this.candidates = candidates;
        this.screener = screener;
    }

    @EventListener(PickUpDroppedWork.Found.class)
    void afterRestart() {
        run();
    }

    /** @return how many candidates were sent for screening */
    public int run() {
        List<Long> ids = candidates.findNeedingScreening().stream()
                .filter(id -> !work.isMine(BackgroundWork.Kind.SCREENING, id)).toList();
        if (!ids.isEmpty()) {
            log.info("Catch-up: re-screening {} candidate(s) stuck or without a current score", ids.size());
        }
        ids.forEach(screener::screenInBackground);
        return ids.size();
    }
}
