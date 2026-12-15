import {
  ClassifiedField,
  CandidateProfile,
  CandidateFacts,
  ResumeOption
} from '../shared/types';

export class EvidenceMapper {
  mapCandidateEvidence(
    fields: ClassifiedField[],
    profile?: CandidateProfile,
    facts?: CandidateFacts,
    resumes?: ResumeOption[]
  ): ClassifiedField[] {
    const primaryResume = resumes?.find((r) => r.is_primary) || resumes?.[0];

    return fields.map((field) => {
      const updated = { ...field };

      switch (field.category) {
        case 'first_name': {
          const val = (facts as any)?.first_name || this.extractFirstName(profile?.name || (facts as any)?.full_name || '');
          if (val) {
            updated.proposedValue = val;
            updated.provenance = (facts as any)?.first_name ? 'candidate_fact' : 'verified_profile';
            updated.confidence = 0.95;
          } else {
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'last_name': {
          const val = (facts as any)?.last_name || this.extractLastName(profile?.name || (facts as any)?.full_name || '');
          if (val) {
            updated.proposedValue = val;
            updated.provenance = (facts as any)?.last_name ? 'candidate_fact' : 'verified_profile';
            updated.confidence = 0.95;
          } else {
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'full_name': {
          const factFullName = (facts as any)?.full_name ||
            (((facts as any)?.first_name || (facts as any)?.last_name)
              ? `${(facts as any)?.first_name || ''} ${(facts as any)?.last_name || ''}`.trim()
              : '');
          const fullName = profile?.name || factFullName;
          if (fullName) {
            updated.proposedValue = fullName;
            updated.provenance = profile?.name ? 'verified_profile' : 'candidate_fact';
            updated.confidence = 0.98;
          } else {
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'email': {
          if (profile?.email) {
            updated.proposedValue = profile.email;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.99;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'phone': {
          if (profile?.phone) {
            updated.proposedValue = profile.phone;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.95;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'location': {
          if (profile?.location) {
            updated.proposedValue = profile.location;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.90;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'linkedin_url': {
          if (facts?.linkedin_url) {
            updated.proposedValue = facts.linkedin_url;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.98;
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'github_url': {
          if (facts?.github_url) {
            updated.proposedValue = facts.github_url;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.98;
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'portfolio_url':
        case 'website_url': {
          const url = profile?.website || facts?.portfolio_url;
          if (url) {
            updated.proposedValue = url;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.95;
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'work_authorization': {
          if (facts?.work_authorization) {
            updated.proposedValue = facts.work_authorization;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.95;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'requires_sponsorship': {
          if (facts?.requires_sponsorship) {
            updated.proposedValue = facts.requires_sponsorship;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.95;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'years_experience': {
          if (facts?.years_of_experience) {
            updated.proposedValue = facts.years_of_experience;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.92;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'university_name': {
          const univ =
            (facts as any)?.university ||
            (facts as any)?.college ||
            (facts as any)?.college_name ||
            (facts as any)?.university_name ||
            (facts as any)?.institution ||
            (facts as any)?.school ||
            '';
          if (univ) {
            updated.proposedValue = univ;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.95;
            updated.answeredByAi = false;
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'graduation_year': {
          const gradYear =
            (facts as any)?.graduation_year ||
            (facts as any)?.year_of_graduation ||
            (facts as any)?.passing_year ||
            '';
          if (gradYear) {
            updated.proposedValue = String(gradYear);
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.92;
            updated.answeredByAi = false;
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'job_id': {
          // Detect job ID from page text, URL, or candidate facts (never fabricate a default ID)
          let detectedJobId = (facts as any)?.job_id || '';
          if (!detectedJobId && typeof document !== 'undefined') {
            const bodyText = document.body ? document.body.innerText : '';
            const href = typeof window !== 'undefined' && window.location ? window.location.href : '';
            const match =
              bodyText.match(/\b(260\d{5}|\d{7,10}|REQ[_\-]?\d{4,8})\b/i) ||
              href.match(/(?:jobId|requisitionId|id)=?([0-9a-zA-Z_\-]+)/i);
            if (match) {
              detectedJobId = match[1];
            }
          }
          if (detectedJobId) {
            updated.proposedValue = detectedJobId;
            updated.provenance = 'ai_grounded';
            updated.confidence = 0.88;
            updated.answeredByAi = true;
            updated.pillLabel = 'Detected from job page';
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'membership_group': {
          const group = (facts as any)?.membership_group || (facts as any)?.group || '';
          if (group) {
            updated.proposedValue = group;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.88;
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'highest_education': {
          const edu =
            facts?.highest_education ||
            (facts as any)?.degree ||
            (facts as any)?.qualification ||
            (facts as any)?.education ||
            (facts as any)?.major ||
            '';
          if (edu) {
            updated.proposedValue = edu;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.92;
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        case 'notice_period': {
          if (facts?.notice_period) {
            updated.proposedValue = facts.notice_period;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.92;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'resume_file': {
          if (primaryResume) {
            updated.proposedValue = `[RESII Resume]: ${primaryResume.title} (v${primaryResume.version})`;
            updated.provenance = 'resume_source';
            updated.confidence = 0.95;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'sensitive_demographic': {
          // Strictly zero-autofill for demographic or EEO queries
          updated.proposedValue = '';
          updated.provenance = 'user_input_required';
          updated.confidence = 0.0;
          updated.requiresUserInput = true;
          updated.approved = false;
          break;
        }

        case 'screening_question': {
          const learned = this.lookupCustomFact(field.label, facts);
          if (learned) {
            updated.proposedValue = learned;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.96;
            updated.requiresUserInput = false;
            updated.approved = true;
            updated.pillLabel = 'Saved Fact';
          } else {
            updated.proposedValue = '';
            updated.requiresUserInput = true;
            updated.provenance = 'user_input_required';
            updated.confidence = 0.0;
            updated.approved = false;
          }
          break;
        }

        default: {
          const learned = this.lookupCustomFact(field.label, facts);
          if (learned) {
            updated.proposedValue = learned;
            updated.provenance = 'candidate_fact';
            updated.confidence = 0.96;
            updated.requiresUserInput = false;
            updated.approved = true;
            updated.pillLabel = 'Saved Fact';
          } else {
            updated.requiresUserInput = true;
            updated.approved = false;
          }
        }
      }

      return updated;
    });
  }

  private normalizeFactKey(question: string): string {
    return (question || '')
      .toLowerCase()
      .replace(/[^a-z0-9\s]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 160);
  }

  private lookupCustomFact(label: string, facts?: CandidateFacts): string {
    const custom = facts?.custom_answers;
    if (!custom || !label) return '';
    const key = this.normalizeFactKey(label);
    if (!key) return '';
    const exact = custom[key];
    if (exact && typeof exact.answer === 'string' && exact.answer.trim()) {
      return exact.answer.trim();
    }
    return '';
  }

  private extractFirstName(fullName: string): string {
    const parts = fullName.trim().split(/\s+/);
    return parts[0] || '';
  }

  private extractLastName(fullName: string): string {
    const parts = fullName.trim().split(/\s+/);
    return parts.length > 1 ? parts.slice(1).join(' ') : '';
  }
}

export const evidenceMapper = new EvidenceMapper();
