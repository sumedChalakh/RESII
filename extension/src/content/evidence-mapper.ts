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
          const isSelectLike =
            field.type === 'select' ||
            field.type === 'select-one' ||
            /\b(country\s*code|dial\s*code|calling\s*code|isd|phone\s*code)\b/i.test(updated.label || '');
          if (isSelectLike) {
            const derived = this.deriveCountryInfo(profile?.location, profile?.phone, facts);
            const dialMatch = (profile?.phone || '').trim().match(/^(\+\d{1,4})/);
            const dialCode = dialMatch ? dialMatch[1] : derived.dialCode;
            if (dialCode) {
              updated.proposedValue = dialCode;
              updated.provenance = 'verified_profile';
              updated.confidence = 0.96;
              updated.requiresUserInput = false;
              updated.approved = true;
            } else {
              updated.requiresUserInput = true;
              updated.approved = false;
            }
          } else if (profile?.phone) {
            updated.proposedValue = profile.phone;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.95;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'location': {
          const labelLower = (updated.label || '').toLowerCase();
          const derived = this.deriveCountryInfo(profile?.location, profile?.phone, facts);
          if (/\b(country\s*code|dial\s*code|calling\s*code|isd|phone\s*code)\b/.test(labelLower)) {
            if (derived.dialCode) {
              updated.proposedValue = derived.dialCode;
              updated.provenance = 'verified_profile';
              updated.confidence = 0.94;
              updated.requiresUserInput = false;
              updated.approved = true;
            } else {
              updated.requiresUserInput = true;
              updated.approved = false;
            }
          } else if (/\bcountry\b/.test(labelLower) && !/\bcode\b/.test(labelLower)) {
            if (derived.countryName) {
              updated.proposedValue = derived.countryName;
              updated.provenance = 'verified_profile';
              updated.confidence = 0.94;
              updated.requiresUserInput = false;
              updated.approved = true;
            } else {
              updated.requiresUserInput = true;
              updated.approved = false;
            }
          } else if (profile?.location) {
            updated.proposedValue = profile.location;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.90;
          } else {
            updated.requiresUserInput = true;
          }
          break;
        }

        case 'linkedin_url': {
          const val =
            facts?.linkedin_url ||
            this.lookupCustomFact(updated.label, facts) ||
            this.lookupFactByKeyword(['linkedin'], facts);
          if (val) {
            updated.proposedValue = val;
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
          const val =
            facts?.github_url ||
            this.lookupCustomFact(updated.label, facts) ||
            this.lookupFactByKeyword(['github'], facts);
          if (val) {
            updated.proposedValue = val;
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
          const url =
            profile?.website ||
            facts?.portfolio_url ||
            this.lookupCustomFact(updated.label, facts) ||
            this.lookupFactByKeyword(['portfolio', 'personal website', 'personal site'], facts);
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
          const labelLower = (updated.label || '').toLowerCase();
          const derived = this.deriveCountryInfo(profile?.location, profile?.phone, facts);
          if (/\b(country\s*code|dial\s*code|calling\s*code|isd|phone\s*code)\b/.test(labelLower) && derived.dialCode) {
            updated.proposedValue = derived.dialCode;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.93;
            updated.requiresUserInput = false;
            updated.approved = true;
            break;
          }
          if (/\bcountry\b/.test(labelLower) && !/\bcode\b/.test(labelLower) && derived.countryName) {
            updated.proposedValue = derived.countryName;
            updated.provenance = 'verified_profile';
            updated.confidence = 0.93;
            updated.requiresUserInput = false;
            updated.approved = true;
            break;
          }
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

  private lookupFactByKeyword(keywords: string[], facts?: CandidateFacts): string {
    const custom = facts?.custom_answers;
    if (!custom || !keywords.length) return '';
    for (const [k, entry] of Object.entries(custom)) {
      if (!entry || typeof entry.answer !== 'string' || !entry.answer.trim()) continue;
      if (keywords.some((kw) => k.includes(kw))) {
        return entry.answer.trim();
      }
    }
    return '';
  }

  private deriveCountryInfo(
    location?: string,
    phone?: string,
    facts?: CandidateFacts
  ): { countryName: string; dialCode: string; iso: string } {
    const loc = (location || '').toLowerCase();
    const ph = (phone || '').trim();
    const known: Array<{ names: string[]; name: string; dial: string; iso: string }> = [
      { names: ['india', 'maharashtra', 'bangalore', 'bengaluru', 'mumbai', 'delhi', 'hyderabad', 'pune', 'chennai', 'nagpur', 'kolkata', 'noida', 'gurgaon', 'gurugram'], name: 'India', dial: '+91', iso: 'IN' },
      { names: ['united states', 'usa', 'u.s.', 'california', 'new york', 'texas', 'san francisco', 'seattle', 'boston'], name: 'United States', dial: '+1', iso: 'US' },
      { names: ['united kingdom', 'uk', 'england', 'london', 'scotland', 'manchester'], name: 'United Kingdom', dial: '+44', iso: 'GB' },
      { names: ['canada', 'toronto', 'vancouver', 'montreal', 'ontario'], name: 'Canada', dial: '+1', iso: 'CA' },
      { names: ['australia', 'sydney', 'melbourne', 'brisbane'], name: 'Australia', dial: '+61', iso: 'AU' },
      { names: ['germany', 'berlin', 'munich', 'frankfurt'], name: 'Germany', dial: '+49', iso: 'DE' },
      { names: ['singapore'], name: 'Singapore', dial: '+65', iso: 'SG' },
    ];
    for (const c of known) {
      if (ph.startsWith(c.dial)) {
        return { countryName: c.name, dialCode: c.dial, iso: c.iso };
      }
      if (loc && c.names.some((n) => loc.includes(n))) {
        return { countryName: c.name, dialCode: c.dial, iso: c.iso };
      }
    }
    const factCountry = this.lookupFactByKeyword(['country'], facts);
    if (factCountry) {
      const fcLow = factCountry.toLowerCase();
      for (const c of known) {
        if (fcLow.includes(c.name.toLowerCase()) || fcLow === c.iso.toLowerCase()) {
          return { countryName: c.name, dialCode: c.dial, iso: c.iso };
        }
      }
      return { countryName: factCountry, dialCode: '', iso: '' };
    }
    return { countryName: '', dialCode: '', iso: '' };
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
