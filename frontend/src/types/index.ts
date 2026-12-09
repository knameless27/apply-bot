export interface JobOffer {
  id: string;
  source: string;
  external_id: string;
  title: string;
  company: string;
  url: string;
  location: string;
  description: string;
}

export interface CandidateProfile {
  id: string;
  name: string;
  skills: string[];
  min_salary: number;
  remote_only: boolean;
}
