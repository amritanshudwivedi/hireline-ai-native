package com.hireline.app.interviewer;

import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import com.hireline.app.work.BackgroundWork;
import com.hireline.app.work.PickUpDroppedWork;
import com.hireline.core.port.RoundFeedbackRepository;

/** A restart while the AI was summarizing a transcript: summarize again, in the background. */
@Component
class ResumeSummaries {

    private final RoundFeedbackRepository feedback;
    private final SummarizeRound summarize;
    private final BackgroundWork work;

    ResumeSummaries(RoundFeedbackRepository feedback, SummarizeRound summarize, BackgroundWork work) {
        this.work = work;
        this.feedback = feedback;
        this.summarize = summarize;
    }

    @EventListener(PickUpDroppedWork.Found.class)
    void afterRestart() {
        feedback.findSummarizing().stream().filter(id -> !work.isMine(BackgroundWork.Kind.ROUND_SUMMARY, id))
                .forEach(summarize::summarizeInBackground);
    }
}
