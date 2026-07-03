export type Tender = {
  id: number;
  source_portal: string;
  tender_id: string;
  reference_number: string;
  title: string;
  buyer_organisation: string;
  buyer_department: string;
  tender_type: string;
  tender_category: string;
  product_category: string;
  work_description: string;
  location: string;
  pincode: string;
  tender_value_inr: string;
  emd_amount_inr: string;
  tender_fee_inr: string;
  published_date: string;
  submission_deadline: string;
  bid_opening_date: string;
  period_of_work_days: string;
  required_documents: string;
  document_names: string;
  document_links: string;
  detail_url: string;
  source_url: string;
  status: string;
  extraction_confidence: number;
};

export type TenderList = {
  total: number;
  items: Tender[];
};

export type Company = {
  id: number;
  tenant_id: number;
  name: string;
  legal_name: string;
  industry: string;
  location: string;
  gstin: string;
  pan: string;
  annual_turnover_inr: string;
  years_experience: number;
  capabilities: string;
  certifications: string;
};

export type CompanyDocument = {
  id: number;
  company_id: number;
  document_type: string;
  file_name: string;
  storage_path: string;
  status: string;
  confidence: number;
  uploaded_at: string;
};

export type CompanyDocumentUpdate = {
  document_type: string;
  file_name: string;
  status: string;
  confidence: number;
};

export type MatchReport = {
  id: number;
  tender_id: number;
  company_id: number;
  score: number;
  eligibility_status: string;
  deadline_risk: string;
  missing_documents: string;
  weak_documents: string;
  strengths: string;
  recommendations: string;
  source_provenance: string;
  model_version: string;
  created_at: string;
};

export type Metrics = {
  tenders: number;
  companies: number;
  reports: number;
  open_tenders: number;
  avg_match_score: number;
  parser_success_rate: number;
  document_extraction_success_rate: number;
};

export type ScraperRun = {
  id: number;
  source_id: number | null;
  status: string;
  records_found: number;
  records_inserted: number;
  error_message: string;
  started_at: string;
  finished_at: string | null;
};
