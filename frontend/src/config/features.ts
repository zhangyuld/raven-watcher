import features from '../../../backend/app/features.json'

/** Retained multi-persona UI and scheduling can be restored from the shared build-time switch. */
export const MULTI_PERSONA_DISCUSSION_ENABLED: boolean = features.multi_persona_discussion === true
