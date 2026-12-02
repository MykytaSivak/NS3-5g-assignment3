#include "ns3/antenna-module.h"
#include "ns3/applications-module.h"
#include "ns3/buildings-module.h"
#include "ns3/core-module.h"
#include "ns3/flow-monitor-module.h"
#include "ns3/internet-module.h"
#include "ns3/mobility-module.h"
#include "ns3/network-module.h"
#include "ns3/nr-module.h"
#include "ns3/nr-radio-environment-map-helper.h"
#include "ns3/point-to-point-module.h"
#include "ns3/sfnsf.h"
#include "ns3/spectrum-channel.h"
#include "ns3/three-gpp-propagation-loss-model.h"
#include "ns3/traffic-generator-helper.h"
#include "ns3/traffic-generator-ngmn-ftp-multi.h"
#include "ns3/traffic-generator-ngmn-gaming.h"
#include "ns3/traffic-generator-ngmn-video.h"
#include "ns3/traffic-generator-ngmn-voip.h"
#include "ns3/traffic-generator.h"

#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

using namespace ns3;

// Called when a handover procedure begins
static void NotifyHandoverStart(uint64_t imsi, uint16_t cellId, uint16_t rnti,
                                uint16_t targetCellId) {
  std::cout << "\n[HANDOVER START]"
            << " Time: " << Simulator::Now().GetSeconds() << " s"
            << " | IMSI: " << imsi << " | Source cell: " << cellId
            << " | RNTI: " << rnti << " | Target cell: " << targetCellId
            << "\n";
}

// Called after a successful handover
static void NotifyHandoverEnd(uint64_t imsi, uint16_t cellId, uint16_t rnti) {
  std::cout << "\n[HANDOVER SUCCESS]"
            << " Time: " << Simulator::Now().GetSeconds() << " s"
            << " | IMSI: " << imsi << " | New cell: " << cellId
            << " | RNTI: " << rnti << "\n";
}

// Record RSRP and RSRQ measurements
static void RecordRsrp(std::ofstream *output, Ptr<MobilityModel> mobility,
                       uint16_t rnti, uint16_t cellId, double rsrp, double rsrq,
                       bool servingCell, uint8_t bwpId) {
  Vector pos = mobility->GetPosition();

  if (std::isfinite(rsrp)) {
    *output << Simulator::Now().GetSeconds() << "," << cellId << ","
            << static_cast<uint32_t>(bwpId) << "," << rnti << "," << servingCell
            << "," << pos.x << "," << pos.y << "," << pos.z << "," << rsrp
            << "," << rsrq << "\n";
  }
}

// Record downlink SINR measurements
static void RecordSinr(std::ofstream *output, Ptr<MobilityModel> mobility,
                       bool controlChannel, uint16_t cellId, uint16_t rnti,
                       double sinr, uint16_t bwpId) {
  // Reject invalid values before logarithmic conversion
  if (!std::isfinite(sinr) || sinr <= 0.0) {
    return;
  }

  Vector pos = mobility->GetPosition();

  double sinrDb = 10.0 * std::log10(sinr);

  *output << Simulator::Now().GetSeconds() << "," << cellId << "," << bwpId
          << "," << rnti << "," << (controlChannel ? "control" : "data") << ","
          << pos.x << "," << pos.y << "," << pos.z << "," << sinrDb << "\n";
}

// Count bytes received by an application
static void RecordApplicationRx(uint64_t *totalBytes, Ptr<const Packet> packet,
                                const Address &from) {
  *totalBytes += packet->GetSize();
}

// Record data resource allocation on the shared BWP.
static void RecordSlotUsage(std::ofstream *output, const SfnSf &sfnSf,
                            uint32_t scheduledUe, uint32_t usedReg,
                            uint32_t usedSym, uint32_t availableRb,
                            uint32_t availableSym, uint16_t bwpId,
                            uint16_t cellId) {
  *output << Simulator::Now().GetSeconds() << "," << cellId << "," << bwpId
          << "," << scheduledUe << "," << usedReg << "," << usedSym << ","
          << availableRb << "," << availableSym << "\n";
}

// Record entry into the initial random-access RRC state. This is a
// procedure-start marker, not necessarily the exact PRACH transmission time.
static void RecordAccessState(std::ofstream *output, uint32_t ueId,
                              uint64_t imsi, uint16_t cellId, uint16_t rnti,
                              NrUeRrc::State oldState,
                              NrUeRrc::State newState) {
  if (newState == NrUeRrc::IDLE_RANDOM_ACCESS) {
    *output << Simulator::Now().GetSeconds() << "," << ueId << "," << imsi
            << "," << cellId << "," << rnti << ",random_access_start\n";
  }
}

// Record RRC events with their real UE index, IMSI and cell-local RNTI.
static void RecordAccessEvent(std::ofstream *output, uint32_t ueId,
                              std::string event, uint64_t imsi, uint16_t cellId,
                              uint16_t rnti) {
  *output << Simulator::Now().GetSeconds() << "," << ueId << "," << imsi << ","
          << cellId << "," << rnti << "," << event << "\n";
  std::cout << "[ACCESS] UE " << ueId << " | IMSI: " << imsi
            << " | Cell: " << cellId << " | RNTI: " << rnti << " | " << event
            << " | Time: " << Simulator::Now().GetSeconds() << " s\n";
}

// A project-local, simplified NGMN-inspired web workload. A page is a main
// object plus embedded objects, transferred as a paced byte burst over the
// configured transport (TCP by default; UDP is a synthetic fallback).
// This models page transfers and reading pauses, not HTTP requests/parsing.
namespace ns3 {
class TrafficGeneratorNgmnWeb : public TrafficGenerator {
public:
  struct Page {
    double start;
    uint32_t mainBytes;
    uint32_t objects;
    uint32_t embeddedBytes;
    double completed = -1.0;
    double readingSeconds = -1.0;
  };

  static TypeId GetTypeId() {
    static TypeId tid =
        TypeId("ns3::TrafficGeneratorNgmnWeb")
            .SetParent<TrafficGenerator>()
            .SetGroupName("Applications")
            .AddConstructor<TrafficGeneratorNgmnWeb>()
            .AddAttribute("Remote", "Destination address", AddressValue(),
                          MakeAddressAccessor(&TrafficGenerator::SetRemote),
                          MakeAddressChecker())
            .AddAttribute("Protocol", "Transport socket factory",
                          TypeIdValue(TcpSocketFactory::GetTypeId()),
                          MakeTypeIdAccessor(&TrafficGenerator::SetProtocol),
                          MakeTypeIdChecker());
    return tid;
  }

  TrafficGeneratorNgmnWeb() {
    m_random = CreateObject<UniformRandomVariable>();
    // Explicit, isolated stream; RNG seed and run still select the realization.
    m_random->SetStream(9000);
  }

  const std::vector<Page> &GetPages() const { return m_pages; }

private:
  void StartApplication() override {
    m_running = true;
    BeginPage();
  }

  void StopApplication() override {
    m_running = false;
    m_nextPage.Cancel();
    TrafficGenerator::StopApplication();
  }

  void BeginPage() {
    if (m_running) {
      SendPacketBurst();
    }
  }

  void GenerateNextPacketBurstSize() override {
    Page page{Simulator::Now().GetSeconds(), m_random->GetInteger(10000, 30000),
              m_random->GetInteger(2, 6), 0};
    for (uint32_t j = 0; j < page.objects; ++j) {
      page.embeddedBytes += m_random->GetInteger(2000, 12000);
    }
    m_pages.push_back(page);
    SetPacketBurstSizeInBytes(page.mainBytes + page.embeddedBytes);
  }

  uint32_t GetNextPacketSize() const override { return 1000; }
  Time GetNextPacketTime() const override { return MilliSeconds(1); }

  void PacketBurstSent() override {
    NS_ABORT_MSG_IF(m_pages.empty(),
                    "Web burst completed without a page record");
    auto &page = m_pages.back();
    page.completed = Simulator::Now().GetSeconds();
    if (m_running) {
      page.readingSeconds = m_random->GetValue(1.0, 3.0);
      m_nextPage =
          Simulator::Schedule(Seconds(page.readingSeconds),
                              &TrafficGeneratorNgmnWeb::BeginPage, this);
    }
  }

  Ptr<UniformRandomVariable> m_random;
  std::vector<Page> m_pages;
  EventId m_nextPage;
  bool m_running = false;
};
NS_OBJECT_ENSURE_REGISTERED(TrafficGeneratorNgmnWeb);
} // namespace ns3

int main(int argc, char *argv[]) {
  // Simulation parameters
  uint32_t numUes = 5;
  double simTime = 10.0;
  uint32_t rngSeed = 1;
  uint64_t rngRun = 1;

  // Mobility parameters
  bool enableMobility = false;
  double ueSpeed = 20.0;

  // Handover parameters
  double handoverHysteresis = 1.5;
  uint32_t handoverTttMs = 128;

  // Network geometry
  double interSiteDistance = 300.0;
  // Separate bonus mode: seven sites, three directional cells per site.
  bool enableSectors = false;
  bool enableIpv6 = false;
  bool enableTrafficGenerators = false;
  double webStart = 1.0;
  std::string webTransport = "TCP";

  // NR radio parameters
  double centralFrequency = 28e9;
  double bandwidth = 100e6;
  double gnbTxPower = 30.0;

  uint32_t numerologyBwp0 = 2;
  uint32_t numerologyBwp1 = 3;

  // Controlled saturation experiment
  bool enableSaturation = false;
  double saturationRateMbps = 50.0;

  // Bonus task: restrict DL and UL scheduling on the shared BWP in gNB 0.
  uint32_t notchPercent = 0;

  // Same-cell BWP switching
  double bwpSwitchHysteresis = 3.0;

  // Application traffic configuration
  bool enableMixedTraffic = false;

  uint32_t videoBwp = 0;
  uint32_t webBwp = 1;

  uint64_t videoGbr = 100000;
  uint64_t videoMbr = 1000000;

  // Protocol layer measurement configuration
  bool enableLayerTraces = false;
  bool enableAccessTraces = false;
  bool enablePcap = false;
  bool enableDelayTraces = false;
  double delayInterval = 0.1;

  // Controlled obstacle experiment: keep the condition model fixed in both
  // runs.
  bool buildingAware = false;
  bool enableObstacles = false;

  // Standalone downlink radio environment map
  bool enableRem = false;
  uint32_t remBwp = 0;
  uint32_t remRes = 12;
  uint32_t remIterations = 1;
  double remHeight = 1.5;

  // Command-line arguments
  CommandLine cmd(__FILE__);

  cmd.AddValue("enableTrafficGenerators",
               "Run native NGMN and custom web generators",
               enableTrafficGenerators);
  cmd.AddValue("webStart", "Custom web generator start time in seconds",
               webStart);
  cmd.AddValue("webTransport", "Custom web generator transport (TCP or UDP)",
               webTransport);
  cmd.AddValue("enableIpv6", "Run stationary bidirectional IPv6 UDP validation",
               enableIpv6);
  cmd.AddValue("numUes", "Number of user devices", numUes);
  cmd.AddValue("enableSectors", "Enable three directional sectors per site",
               enableSectors);

  cmd.AddValue("simTime", "Simulation duration in seconds", simTime);
  cmd.AddValue("rngSeed", "Random number generator seed", rngSeed);
  cmd.AddValue("rngRun", "Random number generator run (substream index)",
               rngRun);

  cmd.AddValue("isd", "Inter-site distance in meters", interSiteDistance);

  cmd.AddValue("frequency", "Central frequency in Hz", centralFrequency);

  cmd.AddValue("bandwidth", "Total bandwidth in Hz", bandwidth);

  cmd.AddValue("txPower", "Total gNodeB Tx power in dBm", gnbTxPower);

  cmd.AddValue("numerologyBwp0", "Numerology of BWP 0", numerologyBwp0);

  cmd.AddValue("numerologyBwp1", "Numerology of BWP 1", numerologyBwp1);

  cmd.AddValue("enableMobility", "Enable movement and automatic handover",
               enableMobility);
  cmd.AddValue("ueSpeed", "Moving UE speed in m/s", ueSpeed);

  cmd.AddValue("handoverHysteresis", "A3 handover hysteresis in dB",
               handoverHysteresis);

  cmd.AddValue("handoverTttMs", "Handover time to trigger in milliseconds",
               handoverTttMs);

  cmd.AddValue("enableMixedTraffic", "Enable video streaming and HTTP traffic",
               enableMixedTraffic);

  cmd.AddValue("videoBwp", "Bandwidth part for video traffic", videoBwp);

  cmd.AddValue("webBwp", "Bandwidth part for web traffic", webBwp);

  cmd.AddValue("videoGbr", "Video guaranteed bit rate in bit/s", videoGbr);

  cmd.AddValue("videoMbr", "Video maximum bit rate in bit/s", videoMbr);

  cmd.AddValue("enableLayerTraces", "Enable MAC and RLC protocol traces",
               enableLayerTraces);

  cmd.AddValue("enableAccessTraces",
               "Enable RRC access events and MAC/PHY control traces",
               enableAccessTraces);

  cmd.AddValue("bwpSwitchHysteresis",
               "Same-cell BWP switching hysteresis in dB", bwpSwitchHysteresis);

  cmd.AddValue("enableSaturation", "Enable shared-BWP congestion experiment",
               enableSaturation);

  cmd.AddValue("saturationRateMbps",
               "Offered UDP load per competing UE in Mbps", saturationRateMbps);

  cmd.AddValue(
      "notchPercent",
      "Requested percentage of shared-cell DL and UL RBGs to notch (0-50)",
      notchPercent);

  cmd.AddValue("enablePcap", "Capture the remote host point-to-point link",
               enablePcap);
  cmd.AddValue("enableDelayTraces", "Sample per-UE downlink IP delay",
               enableDelayTraces);
  cmd.AddValue("delayInterval", "Delay sampling interval in seconds",
               delayInterval);

  cmd.AddValue("buildingAware",
               "Use geometry-based building channel conditions in REM mode",
               buildingAware);
  cmd.AddValue("enableObstacles",
               "Add the reference building in building-aware REM mode",
               enableObstacles);

  cmd.AddValue("enableRem", "Generate a standalone downlink coverage REM",
               enableRem);
  cmd.AddValue("remBwp", "Bandwidth part used for the REM", remBwp);
  cmd.AddValue("remRes", "Grid resolution per axis (helper intervals)", remRes);
  cmd.AddValue("remIterations", "Channel realizations per REM point",
               remIterations);
  cmd.AddValue("remHeight", "REM receiver height in meters", remHeight);

  cmd.Parse(argc, argv);

  if (enableTrafficGenerators) {
    NS_ABORT_MSG_IF(
        numUes != 5 || !std::isfinite(simTime) || simTime < 5.0,
        "Traffic generator mode requires five UEs and simTime >= 5 s");
    NS_ABORT_MSG_IF(!std::isfinite(webStart) || webStart < 0.2 ||
                        webStart >= simTime - 1.0,
                    "webStart must be at least 0.2 s and before source stop");
    NS_ABORT_MSG_IF(webTransport != "TCP" && webTransport != "UDP",
                    "webTransport must be TCP or UDP");
    NS_ABORT_MSG_IF(enableIpv6 || enableSectors || enableMobility ||
                        enableMixedTraffic || enableSaturation || enableRem ||
                        buildingAware || enableAccessTraces ||
                        enableLayerTraces || enableDelayTraces,
                    "Traffic generator mode is a separate stationary IPv4 "
                    "experiment; PCAP is supported");
  }

  if (enableIpv6) {
    NS_ABORT_MSG_IF(
        numUes != 5 || !std::isfinite(simTime) || simTime < 5.0,
        "IPv6 validation requires five UEs and simTime >= 5 seconds");
    NS_ABORT_MSG_IF(
        enableSectors || enableMobility || enableMixedTraffic ||
            enableSaturation || enableRem || buildingAware ||
            enableAccessTraces || enableLayerTraces || enableDelayTraces,
        "IPv6 validation is a separate stationary UDP mode; PCAP is supported");
  }

  if (enableSectors) {
    NS_ABORT_MSG_IF(numUes != 21,
                    "Sector mode requires --numUes=21 (one per sector)");
    NS_ABORT_MSG_IF(
        enableMobility || enableMixedTraffic || enableSaturation ||
            buildingAware,
        "Sector mode is a separate stationary UDP or REM experiment");
    NS_ABORT_MSG_IF(!std::isfinite(interSiteDistance) ||
                        interSiteDistance < 150.0,
                    "Sector experiment requires finite ISD >= 150 m");
  }

  NS_ABORT_MSG_IF(enableObstacles && !buildingAware,
                  "Obstacles require --buildingAware=1");
  NS_ABORT_MSG_IF(buildingAware && !enableRem,
                  "The controlled building experiment requires REM mode");
  NS_ABORT_MSG_IF(buildingAware && std::abs(interSiteDistance - 300.0) > 1e-6,
                  "The fixed building layout requires --isd=300");

  if (enableRem) {
    NS_ABORT_MSG_IF(
        enableMobility || enableMixedTraffic || enableSaturation ||
            enableAccessTraces || enableLayerTraces || enablePcap ||
            enableDelayTraces,
        "REM is a separate mode; disable traffic experiments and traces");
    NS_ABORT_MSG_IF(remBwp > 1, "Invalid REM bandwidth part");
    NS_ABORT_MSG_IF(remRes < 2 || remRes > 200,
                    "REM resolution must be between 2 and 200");
    NS_ABORT_MSG_IF(remIterations < 1 || remIterations > 100,
                    "REM iterations must be between 1 and 100");
    NS_ABORT_MSG_IF(!std::isfinite(remHeight) || remHeight < 1.5 ||
                        remHeight > 22.5,
                    "Use a UMa receiver height between 1.5 and 22.5 m");
    NS_ABORT_MSG_IF(!std::isfinite(interSiteDistance) ||
                        interSiteDistance <= 0.0,
                    "REM requires positive finite inter-site distance");
    NS_ABORT_MSG_IF(numUes == 0 || !std::isfinite(simTime) || simTime < 1.0,
                    "REM requires at least one UE and simTime >= 1 second");
  }

  NS_ABORT_MSG_IF(enableDelayTraces &&
                      (!std::isfinite(delayInterval) || delayInterval <= 0.0),
                  "Delay interval must be finite and positive");

  Config::SetDefault("ns3::NrUeRrc::BwpSwitchHysteresis",
                     DoubleValue(bwpSwitchHysteresis));

  if (enableMixedTraffic) {
    NS_ABORT_MSG_IF(numUes != 5, "Mixed traffic requires exactly five UEs");

    NS_ABORT_MSG_IF(videoBwp > 1 || webBwp > 1, "Invalid bandwidth part index");

    NS_ABORT_MSG_IF(videoGbr == 0 || videoMbr < videoGbr,
                    "Invalid video bit rate configuration");

    NS_ABORT_MSG_IF(simTime < 2.0,
                    "Mixed traffic requires simTime >= 2 seconds");
  }

  if (enableSaturation) {
    NS_ABORT_MSG_IF(!enableMixedTraffic,
                    "Saturation requires mixed traffic mode");
    NS_ABORT_MSG_IF(enableMobility,
                    "Use stationary UEs for controlled saturation");
    NS_ABORT_MSG_IF(videoBwp != webBwp, "Saturation requires a shared BWP");
    NS_ABORT_MSG_IF(!std::isfinite(saturationRateMbps) ||
                        saturationRateMbps <= 0.0,
                    "Saturation rate must be finite and positive");
    NS_ABORT_MSG_IF(simTime < 3.0, "Saturation requires simTime >= 3 seconds");
  }

  NS_ABORT_MSG_IF(notchPercent > 50, "Notching percentage must be in [0, 50]");
  NS_ABORT_MSG_IF(notchPercent > 0 && !enableSaturation,
                  "Notching requires the controlled saturation experiment");

  // Reproducible random number generation
  NS_ABORT_MSG_IF(rngSeed == 0 || rngSeed >= 4294944443ULL,
                  "RNG seed must be in the range [1, 4294944442]");
  NS_ABORT_MSG_IF(rngRun == 0, "Use an RNG run number of at least 1");
  RngSeedManager::SetSeed(rngSeed);
  RngSeedManager::SetRun(rngRun);
  std::cout << "[RNG] Seed: " << RngSeedManager::GetSeed()
            << " | Run: " << RngSeedManager::GetRun() << "\n";

  // Create the hexagonal network topology
  HexagonalGridScenarioHelper scenario;

  // Apply the default UMa scenario parameters first
  scenario.SetScenarioParameters("UMa");

  // Override the default geometry
  scenario.SetSectorization(enableSectors
                                ? HexagonalGridScenarioHelper::TRIPLE
                                : HexagonalGridScenarioHelper::SINGLE);

  scenario.m_isd = interSiteDistance;
  scenario.SetNumRings(1);
  scenario.SetUtNumber(numUes);

  scenario.AssignStreams(1);
  if (enableMobility) {
    NS_ABORT_MSG_IF(numUes < 5,
                    "Mobility experiment requires at least five UEs");

    NS_ABORT_MSG_IF(ueSpeed <= 0.0, "UE speed must be positive");

    // Request constant-velocity mobility models.
    // Actual velocities are configured below.
    scenario.CreateScenarioWithMobility(Vector(1.0, 0.0, 0.0),
                                        Vector(1.0, 0.0, 0.0), 0.0);
  } else {
    scenario.CreateScenario();
  }

  // Retrieve base stations and user devices
  NodeContainer gnbNodes = scenario.GetBaseStations();
  NodeContainer ueNodes = scenario.GetUserTerminals();

  if (enableSectors) {
    NS_ABORT_MSG_IF(scenario.GetNumSites() != 7 || gnbNodes.GetN() != 21 ||
                        ueNodes.GetN() != 21,
                    "Expected 7 sites, 21 sector cells and 21 UEs");
    // Controlled placement: 60 m horizontally along each assigned boresight.
    // The scenario helper's original gnuplot file predates this repositioning;
    // use sector-layout.csv or rem-positions.csv for the actual coordinates.
    for (uint32_t i = 0; i < ueNodes.GetN(); ++i) {
      const auto cell = scenario.GetCellIndex(i);
      const double angle = scenario.GetAntennaOrientationRadians(cell);
      const auto gnb =
          gnbNodes.Get(cell)->GetObject<MobilityModel>()->GetPosition();
      auto mob = ueNodes.Get(i)->GetObject<MobilityModel>();
      const double height = mob->GetPosition().z;
      mob->SetPosition(Vector(gnb.x + 60.0 * std::cos(angle),
                              gnb.y + 60.0 * std::sin(angle), height));
    }
  }

  // One fixed office building east of the central gNB. The empty-building
  // control uses the same deterministic condition model and node geometry.
  if (buildingAware) {
    std::ofstream buildings("obstacle-buildings.csv");
    NS_ABORT_MSG_IF(!buildings.is_open(), "Cannot open obstacle geometry file");
    buildings
        << "building_id,x_min_m,x_max_m,y_min_m,y_max_m,z_min_m,z_max_m\n";
    if (enableObstacles) {
      Ptr<Building> building = CreateObject<Building>();
      building->SetBoundaries(Box(45.0, 105.0, -25.0, 25.0, 0.0, 24.0));
      building->SetBuildingType(Building::Office);
      building->SetExtWallsType(Building::ConcreteWithWindows);
      building->SetNFloors(8);
      building->SetNRoomsX(3);
      building->SetNRoomsY(3);
      buildings << "0,45,105,-25,25,0,24\n";
    }
    BuildingsHelper::Install(gnbNodes);
    BuildingsHelper::Install(ueNodes);
    std::cout << "[BUILDINGS] Geometry-based conditions | Buildings: "
              << (enableObstacles ? 1 : 0) << "\n";
  }

  // Place UE 2 near UE 0 for shared-cell competition.
  if (enableSaturation) {
    Vector pos = ueNodes.Get(0)->GetObject<MobilityModel>()->GetPosition();
    pos.x += 5.0;
    ueNodes.Get(2)->GetObject<MobilityModel>()->SetPosition(pos);

    std::cout << "[SATURATION] UE 2 relocated near UE 0\n";
  }

  // =====================================================
  // UE mobility configuration
  // =====================================================

  if (enableMobility) {
    // Initially keep every UE stationary
    for (uint32_t i = 0; i < ueNodes.GetN(); ++i) {
      auto mobility =
          ueNodes.Get(i)->GetObject<ConstantVelocityMobilityModel>();

      NS_ABORT_MSG_IF(!mobility, "Mobility model not found");

      mobility->SetVelocity(Vector(0.0, 0.0, 0.0));
    }

    // Select UE 4 as the moving user
    auto movingMobility =
        ueNodes.Get(4)->GetObject<ConstantVelocityMobilityModel>();

    Vector start = movingMobility->GetPosition();

    // Move towards the central base station
    Vector target = gnbNodes.Get(0)->GetObject<MobilityModel>()->GetPosition();

    double dx = target.x - start.x;
    double dy = target.y - start.y;

    double distance = std::hypot(dx, dy);

    NS_ABORT_MSG_IF(distance <= 0.0, "Invalid mobility trajectory");

    Vector velocity(ueSpeed * dx / distance, ueSpeed * dy / distance, 0.0);

    // Stop before reaching the base station itself
    double travelTime = 0.85 * distance / ueSpeed;

    Simulator::Schedule(Seconds(1.0), [movingMobility, velocity]() {
      movingMobility->SetVelocity(velocity);
      std::cout << "\n[MOBILITY] UE 4 started moving\n";
    });

    Simulator::Schedule(Seconds(1.0 + travelTime), [movingMobility]() {
      movingMobility->SetVelocity(Vector(0.0, 0.0, 0.0));
      std::cout << "\n[MOBILITY] UE 4 stopped moving\n";
    });
  }

  // =====================================================
  // NR radio configuration
  // =====================================================

  // Create the NR and core network helpers
  Ptr<NrHelper> nrHelper = CreateObject<NrHelper>();

  Ptr<NrPointToPointEpcHelper> epcHelper =
      CreateObject<NrPointToPointEpcHelper>();

  Ptr<IdealBeamformingHelper> beamformingHelper =
      CreateObject<IdealBeamformingHelper>();

  Ptr<NrChannelHelper> channelHelper = CreateObject<NrChannelHelper>();

  nrHelper->SetEpcHelper(epcHelper);
  nrHelper->SetBeamformingHelper(beamformingHelper);

  // Configure QoS-aware scheduling
  if (enableMixedTraffic) {
    nrHelper->SetSchedulerTypeId(NrMacSchedulerOfdmaQos::GetTypeId());

    nrHelper->SetSchedulerAttribute(
        "SchedLcAlgorithmType", TypeIdValue(NrMacSchedulerLcQos::GetTypeId()));

    // GBR buffered video streaming
    nrHelper->SetGnbBwpManagerAlgorithmAttribute("GBR_NON_CONV_VIDEO",
                                                 UintegerValue(videoBwp));

    nrHelper->SetUeBwpManagerAlgorithmAttribute("GBR_NON_CONV_VIDEO",
                                                UintegerValue(videoBwp));

    // Non-GBR web browsing
    nrHelper->SetGnbBwpManagerAlgorithmAttribute("NGBR_VIDEO_TCP_DEFAULT",
                                                 UintegerValue(webBwp));

    nrHelper->SetUeBwpManagerAlgorithmAttribute("NGBR_VIDEO_TCP_DEFAULT",
                                                UintegerValue(webBwp));
  }

  if (enableMobility) {
    nrHelper->SetHandoverAlgorithmType("ns3::NrA3RsrpHandoverAlgorithm");

    nrHelper->SetHandoverAlgorithmAttribute("Hysteresis",
                                            DoubleValue(handoverHysteresis));

    nrHelper->SetHandoverAlgorithmAttribute(
        "TimeToTrigger", TimeValue(MilliSeconds(handoverTttMs)));
  }

  // Configure the 3GPP Urban Macro propagation channel
  channelHelper->ConfigureFactories(
      "UMa", buildingAware ? "Buildings" : "Default", "ThreeGpp");

  channelHelper->SetPathlossAttribute("ShadowingEnabled", BooleanValue(true));

  // UpdatePeriod belongs to the stochastic channel condition model, not to
  // BuildingsChannelConditionModel, which evaluates the geometry directly.
  if (!buildingAware) {
    channelHelper->SetChannelConditionModelAttribute(
        "UpdatePeriod", TimeValue(MilliSeconds(100)));
  }

  // Configure ideal beamforming
  beamformingHelper->SetAttribute(
      "BeamformingMethod", TypeIdValue(DirectPathBeamforming::GetTypeId()));

  // Create one operation band containing one CC
  // and two bandwidth parts
  CcBwpCreator bwpCreator;

  CcBwpCreator::SimpleOperationBandConf bandConfig(centralFrequency, bandwidth,
                                                   1);

  bandConfig.m_numBwp = 2;

  OperationBandInfo band =
      bwpCreator.CreateOperationBandContiguousCc(bandConfig);

  channelHelper->AssignChannelsToBands({band});

  BandwidthPartInfoPtrVector allBwps = CcBwpCreator::GetAllBwps({band});

  // Configure gNodeB antenna arrays
  nrHelper->SetGnbAntennaAttribute("NumRows", UintegerValue(4));

  nrHelper->SetGnbAntennaAttribute("NumColumns", UintegerValue(8));

  if (enableSectors) {
    nrHelper->SetGnbAntennaAttribute(
        "AntennaElement", PointerValue(CreateObject<ThreeGppAntennaModel>()));
  } else {
    nrHelper->SetGnbAntennaAttribute(
        "AntennaElement", PointerValue(CreateObject<IsotropicAntennaModel>()));
  }

  // Configure UE antenna arrays
  nrHelper->SetUeAntennaAttribute("NumRows", UintegerValue(2));

  nrHelper->SetUeAntennaAttribute("NumColumns", UintegerValue(4));

  nrHelper->SetUeAntennaAttribute(
      "AntennaElement", PointerValue(CreateObject<IsotropicAntennaModel>()));

  // Install NR network devices
  NetDeviceContainer gnbDevices = nrHelper->InstallGnbDevice(gnbNodes, allBwps);

  NetDeviceContainer ueDevices = nrHelper->InstallUeDevice(ueNodes, allBwps);

  // Keep the nominal site power fixed: split it among three sectors in
  // sector mode, and split each cell's power equally between its two BWPs.
  const double txPowerPerCell =
      enableSectors ? gnbTxPower - 10.0 * std::log10(3.0) : gnbTxPower;
  double txPowerPerBwp = txPowerPerCell - 10.0 * std::log10(2.0);

  // Configure both BWPs on every gNodeB
  for (uint32_t i = 0; i < gnbDevices.GetN(); ++i) {
    Ptr<NrGnbPhy> phy0 = NrHelper::GetGnbPhy(gnbDevices.Get(i), 0);

    Ptr<NrGnbPhy> phy1 = NrHelper::GetGnbPhy(gnbDevices.Get(i), 1);

    phy0->SetAttribute("Numerology", UintegerValue(numerologyBwp0));

    phy1->SetAttribute("Numerology", UintegerValue(numerologyBwp1));

    phy0->SetTxPower(txPowerPerBwp);
    phy1->SetTxPower(txPowerPerBwp);

    if (enableSectors) {
      const double angle = scenario.GetAntennaOrientationRadians(i);
      for (uint8_t bwp = 0; bwp < 2; ++bwp) {
        auto phy = NrHelper::GetGnbPhy(gnbDevices.Get(i), bwp);
        auto array = DynamicCast<UniformPlanarArray>(
            phy->GetSpectrumPhy()->GetAntenna());
        NS_ABORT_MSG_IF(!array,
                        "Sector antenna must be a uniform planar array");
        array->SetAttribute("BearingAngle", DoubleValue(angle));
        DoubleValue actual;
        array->GetAttribute("BearingAngle", actual);
        NS_ABORT_MSG_IF(std::abs(actual.Get() - angle) > 1e-9,
                        "Sector bearing was not applied");
      }
    }
  }

  // =====================================================
  // Core network and IP configuration
  // =====================================================

  // Separate IPv6 user-plane connectivity experiment. Keep the existing IPv4
  // application and classifier paths unchanged for all previous experiments.
  if (enableIpv6) {
    auto [host, host6] =
        epcHelper->SetupRemoteHost6("10Gb/s", 2500, MilliSeconds(1));
    InternetStackHelper ipv6Internet;
    ipv6Internet.Install(ueNodes);
    auto interfaces6 = epcHelper->AssignUeIpv6Address(ueDevices);
    NS_ABORT_MSG_IF(interfaces6.GetN() != ueDevices.GetN(),
                    "Unexpected IPv6 interface count");
    const auto gateway6 = epcHelper->GetUeDefaultGatewayAddress6();
    Ipv6StaticRoutingHelper routing6;
    std::vector<Ipv6Address> addresses6;
    std::ofstream addresses("ipv6-addresses.csv");
    NS_ABORT_MSG_IF(!addresses.is_open(), "Cannot open IPv6 address output");
    addresses << "ue_id,ue_ipv6,remote_ipv6,gateway_ipv6,interface_index\n";
    std::cout << "\n=== IPv6 configuration ===\nRemote host: " << host6
              << "\nUE gateway: " << gateway6 << "\n";
    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      auto ipv6 = ueNodes.Get(i)->GetObject<Ipv6>();
      int32_t index = ipv6->GetInterfaceForDevice(ueDevices.Get(i));
      NS_ABORT_MSG_IF(index < 0, "UE NR IPv6 interface missing");
      // Address index 0 is link-local; index 1 is the assigned global address.
      auto addr = interfaces6.GetAddress(i, 1);
      NS_ABORT_MSG_IF(addr.IsAny() || addr.IsLinkLocal(),
                      "Invalid UE IPv6 address");
      addresses6.push_back(addr);
      routing6.GetStaticRouting(ipv6)->SetDefaultRoute(gateway6, index);
      addresses << i << "," << addr << "," << host6 << "," << gateway6 << ","
                << index << "\n";
      std::cout << "UE " << i << ": " << addr << "\n";
    }
    addresses.close();
    if (enablePcap) {
      Ptr<NetDevice> captureDevice;
      for (uint32_t i = 0; i < host->GetNDevices(); ++i) {
        auto device = host->GetDevice(i);
        if (DynamicCast<PointToPointNetDevice>(device)) {
          NS_ABORT_MSG_IF(captureDevice, "Expected one remote-host P2P device");
          captureDevice = device;
        }
      }
      NS_ABORT_MSG_IF(!captureDevice, "Remote-host P2P device missing");
      PointToPointHelper p2p;
      p2p.EnablePcap("remote-host-ipv6.pcap", captureDevice, true, true);
      std::cout << "[TRACE] Remote-host IPv6 PCAP enabled\n";
    }
    nrHelper->AttachToClosestGnb(ueDevices, gnbDevices);

    ApplicationContainer dlServers, ulServers, dlClients, ulClients;
    constexpr uint32_t count = 50;
    constexpr uint32_t bytes = 1000;
    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      const uint16_t dlPort = 5000 + i;
      const uint16_t ulPort = 6000 + i;
      UdpServerHelper dlServer(dlPort), ulServer(ulPort);
      dlServers.Add(dlServer.Install(ueNodes.Get(i)));
      ulServers.Add(ulServer.Install(host));
      UdpClientHelper dlClient(addresses6[i], dlPort), ulClient(host6, ulPort);
      for (auto *client : {&dlClient, &ulClient}) {
        client->SetAttribute("PacketSize", UintegerValue(bytes));
        client->SetAttribute("MaxPackets", UintegerValue(count));
        client->SetAttribute("Interval", TimeValue(MilliSeconds(10)));
      }
      dlClients.Add(dlClient.Install(host));
      ulClients.Add(ulClient.Install(ueNodes.Get(i)));
    }
    dlServers.Start(Seconds(1.5));
    ulServers.Start(Seconds(1.5));
    dlClients.Start(Seconds(2.0));
    dlClients.Stop(Seconds(2.6));
    ulClients.Start(Seconds(3.0));
    ulClients.Stop(Seconds(3.6));
    dlServers.Stop(Seconds(simTime));
    ulServers.Stop(Seconds(simTime));

    FlowMonitorHelper helper6;
    NodeContainer endpoints;
    endpoints.Add(host);
    endpoints.Add(ueNodes);
    auto monitor6 = helper6.Install(endpoints);
    auto classifier6 =
        DynamicCast<Ipv6FlowClassifier>(helper6.GetClassifier6());
    NS_ABORT_MSG_IF(!classifier6, "IPv6 FlowMonitor classifier not found");
    Simulator::Stop(Seconds(simTime));
    Simulator::Run();
    monitor6->CheckForLostPackets();
    const auto stats6 = monitor6->GetFlowStats();
    std::ofstream results("ipv6-flow-summary.csv");
    NS_ABORT_MSG_IF(!results.is_open(), "Cannot open IPv6 flow output");
    results << std::setprecision(12)
            << "ue_id,direction,cell_id,connected,source_ipv6,destination_ipv6,"
            << "destination_port,offered_packets,tx_packets,rx_packets,"
            << "app_rx_packets,unreceived_packets,delivery_percent,mean_ip_"
               "delay_ms\n";
    uint32_t connectedCount = 0, workingDl = 0, workingUl = 0;
    uint64_t totalTx = 0, totalRx = 0;
    bool countersMatch = true;
    std::cout << "\n=== IPv6 UDP results ===\n";
    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      auto rrc = DynamicCast<NrUeNetDevice>(ueDevices.Get(i))->GetRrc();
      const bool connected = rrc->GetState() == NrUeRrc::CONNECTED_NORMALLY;
      connectedCount += connected;
      for (bool dl : {true, false}) {
        const auto src = dl ? host6 : addresses6[i];
        const auto dst = dl ? addresses6[i] : host6;
        const uint16_t port = (dl ? 5000 : 6000) + i;
        uint64_t tx = 0, rx = 0;
        Time delay = Seconds(0);
        for (const auto &[id, stats] : stats6) {
          const auto tuple = classifier6->FindFlow(id);
          if (tuple.protocol == 17 && tuple.sourceAddress == src &&
              tuple.destinationAddress == dst &&
              tuple.destinationPort == port) {
            tx += stats.txPackets;
            rx += stats.rxPackets;
            delay += stats.delaySum;
          }
        }
        auto server =
            DynamicCast<UdpServer>((dl ? dlServers : ulServers).Get(i));
        NS_ABORT_MSG_IF(!server || rx > tx, "Invalid IPv6 flow counters");
        const uint64_t appRx = server->GetReceived();
        countersMatch &= (appRx == rx && tx == count);
        totalTx += tx;
        totalRx += rx;
        if (dl) {
          workingDl += connected && appRx > 0 && appRx == rx;
        } else {
          workingUl += connected && appRx > 0 && appRx == rx;
        }
        results << i << "," << (dl ? "DL" : "UL") << "," << rrc->GetCellId()
                << "," << connected << "," << src << "," << dst << "," << port
                << "," << count << "," << tx << "," << rx << "," << appRx << ","
                << tx - rx << ",";
        if (tx) {
          results << 100.0 * rx / tx;
        }
        results << ",";
        if (rx) {
          results << delay.GetSeconds() * 1000.0 / rx;
        }
        results << "\n";
        std::cout << "UE " << i << " | " << (dl ? "DL" : "UL")
                  << " | Cell: " << rrc->GetCellId() << " | Tx: " << tx
                  << " | Rx: " << rx << " | App Rx: " << appRx << "\n";
      }
    }
    results.close();
    monitor6->SerializeToXmlFile("ipv6-flowmon.xml", true, true);
    std::cout << "[IPv6] Connected UEs: " << connectedCount << "/"
              << ueDevices.GetN() << " | DL working: " << workingDl << "/"
              << ueDevices.GetN() << " | UL working: " << workingUl << "/"
              << ueDevices.GetN() << " | Received: " << totalRx << "/"
              << totalTx
              << " | Counters match: " << (countersMatch ? "yes" : "no")
              << "\n";
    const bool success = countersMatch && connectedCount == ueDevices.GetN() &&
                         workingDl == ueDevices.GetN() &&
                         workingUl == ueDevices.GetN();
    Simulator::Destroy();
    std::cout << (success ? "IPv6 connectivity validation passed.\n"
                          : "IPv6 connectivity validation failed; inspect "
                            "saved results.\n");
    return success ? 0 : 1;
  }

  // Create the remote host connected to the EPC
  auto [remoteHost, remoteHostAddress] =
      epcHelper->SetupRemoteHost("10Gb/s", 2500, MilliSeconds(1));

  // Capture the wired IP traffic on the remote-host side of the EPC link.
  // This is not an over-the-air NR PHY capture.
  if (enablePcap) {
    Ptr<NetDevice> captureDevice;
    for (uint32_t i = 0; i < remoteHost->GetNDevices(); ++i) {
      auto device = remoteHost->GetDevice(i);
      if (DynamicCast<PointToPointNetDevice>(device)) {
        NS_ABORT_MSG_IF(captureDevice,
                        "Expected exactly one remote-host P2P device");
        captureDevice = device;
      }
    }
    NS_ABORT_MSG_IF(!captureDevice, "Remote-host P2P device not found");
    PointToPointHelper p2p;
    p2p.EnablePcap("remote-host.pcap", captureDevice, true, true);
    std::cout << "[TRACE] Remote-host PCAP enabled\n";
  }

  // Install the Internet protocol stack on the UEs
  InternetStackHelper internet;
  internet.Install(ueNodes);

  // Assign IPv4 addresses to the UEs
  Ipv4InterfaceContainer ueInterfaces =
      epcHelper->AssignUeIpv4Address(ueDevices);

  // Request initial attachment to the closest gNodeB
  if (enableMobility) {
    nrHelper->AddX2Interface(gnbNodes);
  }

  // Connect handover trace callbacks
  if (enableMobility) {
    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      auto ue = DynamicCast<NrUeNetDevice>(ueDevices.Get(i));

      auto rrc = ue->GetRrc();

      bool startTrace = rrc->TraceConnectWithoutContext(
          "HandoverStart", MakeCallback(&NotifyHandoverStart));

      bool endTrace = rrc->TraceConnectWithoutContext(
          "HandoverEndOk", MakeCallback(&NotifyHandoverEnd));

      NS_ABORT_MSG_IF(!startTrace || !endTrace,
                      "Failed to connect handover traces");

      std::cout << "UE " << i << " | IMSI: " << ue->GetImsi() << "\n";
    }
  }

  // =====================================================
  // Radio measurement collection
  // =====================================================

  std::ofstream rsrpFile;
  std::ofstream sinrFile;

  if (enableMobility) {
    rsrpFile.open("mobility-rsrp.csv");
    sinrFile.open("mobility-sinr.csv");

    NS_ABORT_MSG_IF(!rsrpFile.is_open(), "Cannot open RSRP output file");

    NS_ABORT_MSG_IF(!sinrFile.is_open(), "Cannot open SINR output file");

    rsrpFile << std::setprecision(10);
    sinrFile << std::setprecision(10);

    // CSV column names
    rsrpFile << "time_s,cell_id,bwp_id,rnti,serving,"
             << "x_m,y_m,z_m,rsrp_dbm,rsrq_db\n";

    sinrFile << "time_s,cell_id,bwp_id,rnti,channel,"
             << "x_m,y_m,z_m,sinr_db\n";

    // Obtain the mobility model of UE 4
    auto mobility = ueNodes.Get(4)->GetObject<MobilityModel>();

    // Connect measurement traces for every BWP
    for (uint32_t bwp = 0; bwp < allBwps.size(); ++bwp) {
      auto phy = NrHelper::GetUePhy(ueDevices.Get(4), bwp);

      NS_ABORT_MSG_IF(!phy, "UE PHY not found");

      bool rsrpConnected = phy->TraceConnectWithoutContext(
          "ReportUeMeasurements",
          MakeBoundCallback(&RecordRsrp, &rsrpFile, mobility));

      bool dataSinrConnected = phy->TraceConnectWithoutContext(
          "DlDataSinr",
          MakeBoundCallback(&RecordSinr, &sinrFile, mobility, false));

      bool ctrlSinrConnected = phy->TraceConnectWithoutContext(
          "DlCtrlSinr",
          MakeBoundCallback(&RecordSinr, &sinrFile, mobility, true));

      NS_ABORT_MSG_IF(!rsrpConnected || !dataSinrConnected ||
                          !ctrlSinrConnected,
                      "Failed to connect radio measurement traces");

      std::cout << "[TRACE] Radio measurements enabled"
                << " for UE 4, BWP " << bwp << "\n";
    }

    // Export base station positions and cell IDs
    std::ofstream cellFile("mobility-cells.csv");

    NS_ABORT_MSG_IF(!cellFile.is_open(), "Cannot open cell positions file");

    cellFile << std::setprecision(10);
    cellFile << "gnb_id,cell_id,x_m,y_m,z_m\n";

    for (uint32_t i = 0; i < gnbNodes.GetN(); ++i) {
      auto device = DynamicCast<NrGnbNetDevice>(gnbDevices.Get(i));

      Vector pos = gnbNodes.Get(i)->GetObject<MobilityModel>()->GetPosition();

      cellFile << i << "," << device->GetCellId() << "," << pos.x << ","
               << pos.y << "," << pos.z << "\n";
    }
  }

  // Enable protocol layer measurements
  if (enableLayerTraces) {
    nrHelper->EnableDlMacSchedTraces();
    nrHelper->EnableUlMacSchedTraces();
    nrHelper->EnableRlcSimpleTraces();

    std::cout << "[TRACE] MAC and RLC traces enabled\n";

    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      auto ue = DynamicCast<NrUeNetDevice>(ueDevices.Get(i));

      std::cout << "UE " << i << " | IMSI: " << ue->GetImsi() << "\n";
    }
  }

  // Connect access traces before attachment so initial access is captured.
  std::ofstream accessFile;
  if (enableAccessTraces) {
    accessFile.open("random-access-events.csv");
    NS_ABORT_MSG_IF(!accessFile.is_open(), "Cannot open random access trace");
    accessFile << std::setprecision(12);
    accessFile << "time_s,ue_id,imsi,cell_id,rnti,event\n";

    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      auto ue = DynamicCast<NrUeNetDevice>(ueDevices.Get(i));
      auto rrc = ue->GetRrc();
      bool stateOk = rrc->TraceConnectWithoutContext(
          "StateTransition",
          MakeBoundCallback(&RecordAccessState, &accessFile, i));
      bool successOk = rrc->TraceConnectWithoutContext(
          "RandomAccessSuccessful",
          MakeBoundCallback(&RecordAccessEvent, &accessFile, i,
                            std::string("random_access_success")));
      bool errorOk = rrc->TraceConnectWithoutContext(
          "RandomAccessError",
          MakeBoundCallback(&RecordAccessEvent, &accessFile, i,
                            std::string("random_access_error")));
      bool connectionOk = rrc->TraceConnectWithoutContext(
          "ConnectionEstablished",
          MakeBoundCallback(&RecordAccessEvent, &accessFile, i,
                            std::string("connection_established")));
      NS_ABORT_MSG_IF(!stateOk || !successOk || !errorOk || !connectionOk,
                      "Failed to connect RRC access traces");
    }

    // Native NR trace helpers log message types at both endpoints.
    nrHelper->EnableGnbPhyCtrlMsgsTraces();
    nrHelper->EnableUePhyCtrlMsgsTraces();
    nrHelper->EnableGnbMacCtrlMsgsTraces();
    nrHelper->EnableUeMacCtrlMsgsTraces();
    std::cout << "[TRACE] Random access and control message traces enabled\n";
  }

  if (enableSectors) {
    std::ofstream layout("sector-layout.csv");
    NS_ABORT_MSG_IF(!layout.is_open(), "Cannot open sector layout file");
    layout << std::setprecision(10)
           << "site_id,sector_id,gnb_index,cell_id,bearing_deg,"
           << "gnb_x_m,gnb_y_m,gnb_z_m,ue_id,ue_x_m,ue_y_m,ue_z_m,"
           << "site_tx_dbm,cell_tx_dbm,bwp_tx_dbm\n";
    std::cout << "[SECTORS] Sites: " << scenario.GetNumSites()
              << " | Cells: " << gnbDevices.GetN()
              << " | UEs: " << ueDevices.GetN() << "\n";
    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      const auto c = scenario.GetCellIndex(i);
      auto device = DynamicCast<NrGnbNetDevice>(gnbDevices.Get(c));
      const auto g = gnbNodes.Get(c)->GetObject<MobilityModel>()->GetPosition();
      const auto u = ueNodes.Get(i)->GetObject<MobilityModel>()->GetPosition();
      layout << scenario.GetSiteIndex(c) << "," << scenario.GetSectorIndex(c)
             << "," << c << "," << device->GetCellId() << ","
             << scenario.GetAntennaOrientationDegrees(c) << "," << g.x << ","
             << g.y << "," << g.z << "," << i << "," << u.x << "," << u.y << ","
             << u.z << "," << gnbTxPower << "," << txPowerPerCell << ","
             << txPowerPerBwp << "\n";
      // Do not use nearest-distance selection for nearly co-located sectors.
      nrHelper->AttachToGnb(ueDevices.Get(i), gnbDevices.Get(c));
    }
  } else {
    nrHelper->AttachToClosestGnb(ueDevices, gnbDevices);
  }

  // Configure the native scheduler after MAC initialization, before traffic
  // begins at 0.5 s. Preserve the existing scheduler grouping and RF bandwidth.
  // Use identical DL and UL masks on the shared cell/BWP. Older OFDMA
  // implementations validate UL allocations against the DL mask as well.
  // Symmetric notching avoids the direction-dependent mask mismatch.
  if (enableSaturation) {
    auto device = gnbDevices.Get(0);
    Simulator::Schedule(MilliSeconds(100), [device, videoBwp, notchPercent]() {
      auto phy = NrHelper::GetGnbPhy(device, videoBwp);
      auto mac = NrHelper::GetGnbMac(device, videoBwp);
      auto scheduler = DynamicCast<NrMacSchedulerNs3>(
          NrHelper::GetScheduler(device, videoBwp));
      NS_ABORT_MSG_IF(!phy || !mac || !scheduler,
                      "Cannot retrieve shared-cell PHY, MAC or scheduler");

      const uint32_t totalRb = phy->GetRbNum();
      const uint32_t rbPerRbg = mac->GetNumRbPerRbg();
      NS_ABORT_MSG_IF(rbPerRbg == 0 || totalRb < rbPerRbg,
                      "Invalid resource-block grouping after initialization");
      // The scheduler uses complete RBGs (integer division of RB count).
      const uint32_t totalRbg = totalRb / rbPerRbg;
      const uint32_t notchedRbg =
          static_cast<uint32_t>(std::lround(totalRbg * (notchPercent / 100.0)));
      NS_ABORT_MSG_IF(
          notchedRbg >= totalRbg || (notchPercent > 0 && notchedRbg == 0),
          "Requested notch cannot be represented with this RBG count");
      const uint32_t firstNotched = (totalRbg - notchedRbg) / 2;
      std::vector<bool> mask(totalRbg, true);
      for (uint32_t rbg = firstNotched; rbg < firstNotched + notchedRbg;
           ++rbg) {
        mask[rbg] = false;
      }
      // Leave the zero-notch case exactly as in the original experiment.
      if (notchedRbg > 0) {
        scheduler->SetDlNotchedRbgMask(mask);
        scheduler->SetUlNotchedRbgMask(mask);
        NS_ABORT_MSG_IF(
            scheduler->GetDlNotchedRbgMask() != mask ||
                scheduler->GetUlNotchedRbgMask() != mask,
            "Scheduler did not retain the requested DL/UL notch masks");
      }
      const double actualPercent = 100.0 * notchedRbg / totalRbg;
      const auto cellId = DynamicCast<NrGnbNetDevice>(device)->GetCellId();
      std::string maskString;
      for (bool allowed : mask) {
        maskString += allowed ? '1' : '0';
      }
      std::ofstream config("notching-config.csv");
      NS_ABORT_MSG_IF(!config.is_open(),
                      "Cannot open notching configuration file");
      config << std::setprecision(10)
             << "time_s,cell_id,bwp_id,requested_percent,actual_percent,phy_rb,"
             << "rb_per_rbg,total_rbg,notched_rbg,available_dl_rbg,"
             << "notched_rb,available_dl_rb,first_notched_rbg,dl_mask,"
             << "available_ul_rbg,available_ul_rb,ul_mask,direction\n"
             << Simulator::Now().GetSeconds() << "," << cellId << ","
             << videoBwp << "," << notchPercent << "," << actualPercent << ","
             << totalRb << "," << rbPerRbg << "," << totalRbg << ","
             << notchedRbg << "," << totalRbg - notchedRbg << ","
             << notchedRbg * rbPerRbg << ","
             << (totalRbg - notchedRbg) * rbPerRbg << "," << firstNotched << ","
             << maskString << "," << totalRbg - notchedRbg << ","
             << (totalRbg - notchedRbg) * rbPerRbg << "," << maskString
             << ",DL+UL\n";
      config.close();
      NS_ABORT_MSG_IF(!config, "Could not write notching configuration");
      std::cout << "[NOTCHING] Cell: " << cellId << " | BWP: " << videoBwp
                << " | PHY RBs: " << totalRb << " | RBs/RBG: " << rbPerRbg
                << " | Notched DL/UL RBGs: " << notchedRbg << "/" << totalRbg
                << " (" << actualPercent << "%) | Available RBs per direction: "
                << (totalRbg - notchedRbg) * rbPerRbg
                << " | DL/UL Mask: " << maskString << "\n";
    });
  }

  // =====================================================
  // Standalone radio environment map (REM)
  // =====================================================
  // The REM helper stops the simulator on completion. Run it before
  // installing traffic applications so it cannot truncate a traffic test.
  if (enableRem) {
    const std::string tag = "assignment3-bwp" + std::to_string(remBwp);
    const double extent = 1.5 * interSiteDistance;
    Ptr<NrRadioEnvironmentMapHelper> remHelper =
        CreateObject<NrRadioEnvironmentMapHelper>();

    remHelper->SetSimTag(tag);
    remHelper->SetRemMode(NrRadioEnvironmentMapHelper::COVERAGE_AREA);
    remHelper->SetMinX(-extent);
    remHelper->SetMaxX(extent);
    remHelper->SetMinY(-extent);
    remHelper->SetMaxY(extent);
    remHelper->SetResX(static_cast<uint16_t>(remRes));
    remHelper->SetResY(static_cast<uint16_t>(remRes));
    remHelper->SetZ(remHeight);
    remHelper->SetNumOfItToAverage(static_cast<uint16_t>(remIterations));
    remHelper->SetInstallationDelay(MilliSeconds(100));

    // Export actual node positions for plotting, without parsing gnuplot
    // labels.
    std::ofstream positions("rem-positions.csv");
    NS_ABORT_MSG_IF(!positions.is_open(), "Cannot open REM positions file");
    positions << std::setprecision(10);
    positions << "node_type,node_index,x_m,y_m,z_m\n";
    for (uint32_t i = 0; i < gnbNodes.GetN(); ++i) {
      Vector p = gnbNodes.Get(i)->GetObject<MobilityModel>()->GetPosition();
      positions << "gNB," << i << "," << p.x << "," << p.y << "," << p.z
                << "\n";
    }
    for (uint32_t i = 0; i < ueNodes.GetN(); ++i) {
      Vector p = ueNodes.Get(i)->GetObject<MobilityModel>()->GetPosition();
      positions << "UE," << i << "," << p.x << "," << p.y << "," << p.z << "\n";
    }
    positions.close();

    std::cout << "\n=== Downlink REM configuration ===\n"
              << "Mode: CoverageArea\n"
              << "BWP: " << remBwp << "\n"
              << "Grid bounds: " << -extent << " to " << extent << " m\n"
              << "Resolution parameter: " << remRes << " per axis\n"
              << "Receiver height: " << remHeight << " m\n"
              << "Iterations per point: " << remIterations << "\n"
              << "Transmitters: " << gnbDevices.GetN() << "\n"
              << "Output: nr-rem-" << tag << ".out\n";

    // All gNBs are transmitters; UE 0 provides the receiver configuration.
    remHelper->CreateRem(gnbDevices, ueDevices.Get(0),
                         static_cast<uint8_t>(remBwp));
    Simulator::Stop(Seconds(simTime));
    Simulator::Run();
    std::cout << "[REM] Simulator stopped at " << Simulator::Now().GetSeconds()
              << " s\n";
    // After the REM has finished, verify the actual installed condition model
    // and measure a separate shadowing-disabled UMa link at two outdoor probes.
    // Creating this diagnostic after the map avoids changing its RNG sequence.
    if (buildingAware) {
      auto phy =
          NrHelper::GetGnbPhy(gnbDevices.Get(0), static_cast<uint8_t>(remBwp));
      auto actualLoss = DynamicCast<ThreeGppPropagationLossModel>(
          phy->GetSpectrumPhy()
              ->GetSpectrumChannel()
              ->GetPropagationLossModel());
      NS_ABORT_MSG_IF(!actualLoss, "Expected a 3GPP propagation model");
      auto condition = actualLoss->GetChannelConditionModel();
      NS_ABORT_MSG_IF(
          !DynamicCast<BuildingsChannelConditionModel>(condition),
          "Building-aware channel condition model was not installed");
      auto diagnosticLoss = CreateObject<ThreeGppUmaPropagationLossModel>();
      diagnosticLoss->SetFrequency(actualLoss->GetFrequency());
      diagnosticLoss->SetAttribute("ShadowingEnabled", BooleanValue(false));
      diagnosticLoss->SetChannelConditionModel(condition);
      diagnosticLoss->AssignStreams(100000);

      std::ofstream probes("obstacle-link-probes.csv");
      NS_ABORT_MSG_IF(!probes.is_open(), "Cannot open obstacle probe file");
      probes << std::setprecision(10)
             << "probe,gnb_id,x_m,y_m,z_m,frequency_hz,condition,pathloss_db\n";
      auto tx = gnbNodes.Get(0)->GetObject<MobilityModel>();
      for (const bool east : {true, false}) {
        const char *name = east ? "east" : "west";
        Vector position(east ? 150.0 : -150.0, 0.0, 1.5);
        auto probeNode = CreateObject<Node>();
        auto rx = CreateObject<ConstantPositionMobilityModel>();
        probeNode->AggregateObject(rx);
        rx->SetPosition(position);
        auto info = CreateObject<MobilityBuildingInfo>();
        rx->AggregateObject(info);
        info->MakeConsistent(rx);
        auto state = condition->GetChannelCondition(tx, rx);
        NS_ABORT_MSG_IF(!state->IsO2o(),
                        "Diagnostic probes must remain outdoor");
        const bool los = state->IsLos();
        NS_ABORT_MSG_IF(los != !(enableObstacles && east),
                        "Unexpected geometry-based probe condition");
        const double loss = -diagnosticLoss->CalcRxPower(0.0, tx, rx);
        NS_ABORT_MSG_IF(!std::isfinite(loss), "Invalid probe pathloss");
        probes << name << ",0," << position.x << "," << position.y << ","
               << position.z << "," << actualLoss->GetFrequency() << ","
               << (los ? "LOS" : "NLOS") << "," << loss << "\n";
        std::cout << "[OBSTACLE PROBE] " << name << " | "
                  << (los ? "LOS" : "NLOS")
                  << " | UMa pathloss (no shadowing): " << loss << " dB\n";
      }
    }
    Simulator::Destroy();

    std::ifstream mapFile("nr-rem-" + tag + ".out");
    NS_ABORT_MSG_IF(!mapFile.is_open() ||
                        mapFile.peek() == std::ifstream::traits_type::eof(),
                    "REM output missing or empty");

    std::ofstream config("rem-config.csv");
    NS_ABORT_MSG_IF(!config.is_open(), "Cannot open REM configuration file");
    config << std::setprecision(10);
    config
        << "bwp,resolution,iterations,height_m,x_min_m,x_max_m,y_min_m,y_max_m,"
        << "frequency_hz,bandwidth_hz,tx_power_per_bwp_dbm,"
        << "channel_condition,obstacles_enabled,rng_seed,rng_run\n";
    config << remBwp << "," << remRes << "," << remIterations << ","
           << remHeight << "," << -extent << "," << extent << "," << -extent
           << "," << extent << "," << centralFrequency << "," << bandwidth
           << "," << txPowerPerBwp << ","
           << (buildingAware ? "Buildings" : "Default") << ","
           << enableObstacles << "," << rngSeed << "," << rngRun << "\n";
    std::cout << "\nREM generation completed successfully.\n";
    return 0;
  }

  // =====================================================
  // Bonus: native NGMN generators plus custom web generator
  // =====================================================
  if (enableTrafficGenerators) {
    const std::vector<std::string> names = {
        "NGMN_WEB", "NGMN_FTP", "NGMN_VIDEO", "NGMN_GAMING", "NGMN_VOIP"};
    const std::vector<TypeId> types = {
        TrafficGeneratorNgmnWeb::GetTypeId(),
        TrafficGeneratorNgmnFtpMulti::GetTypeId(),
        TrafficGeneratorNgmnVideo::GetTypeId(),
        TrafficGeneratorNgmnGaming::GetTypeId(),
        TrafficGeneratorNgmnVoip::GetTypeId()};
    const std::vector<double> startTimes = {webStart, 1.0, 1.0, 1.0, 1.0};
    const std::vector<std::string> transports = {webTransport, "TCP", "UDP",
                                                 "UDP", "UDP"};
    const double stop = simTime - 1.0;
    ApplicationContainer sources, sinks;
    std::vector<Ptr<TrafficGenerator>> generators;
    std::vector<Ptr<PacketSink>> receivers;
    std::cout << "\n=== Extended traffic-generator configuration ===\n";
    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      const uint16_t port = 8000 + i;
      const std::string protocol = transports.at(i) == "TCP"
                                       ? "ns3::TcpSocketFactory"
                                       : "ns3::UdpSocketFactory";
      TrafficGeneratorHelper helper(
          protocol, InetSocketAddress(ueInterfaces.GetAddress(i), port),
          types.at(i));
      if (i == 3) {
        helper.SetAttribute("IsDownlink", BooleanValue(true));
      }
      // All four native generators retain their default workload parameters.
      auto source = helper.Install(remoteHost);
      auto generator = DynamicCast<TrafficGenerator>(source.Get(0));
      NS_ABORT_MSG_IF(!generator, "Traffic generator installation failed");
      sources.Add(source);
      source.Start(Seconds(startTimes.at(i)));
      generators.push_back(generator);
      PacketSinkHelper sink(protocol,
                            InetSocketAddress(Ipv4Address::GetAny(), port));
      auto receiver = sink.Install(ueNodes.Get(i));
      auto packetSink = DynamicCast<PacketSink>(receiver.Get(0));
      NS_ABORT_MSG_IF(!packetSink, "Packet sink installation failed");
      sinks.Add(receiver);
      receivers.push_back(packetSink);
      std::cout << "UE " << i << " | " << names[i] << " | " << transports.at(i)
                << " | Port " << port << " | " << ueInterfaces.GetAddress(i)
                << " | Start: " << startTimes.at(i) << " s\n";
    }
    sinks.Start(Seconds(0.1));
    sources.Stop(Seconds(stop));
    sinks.Stop(Seconds(simTime));

    FlowMonitorHelper helper;
    NodeContainer endpoints;
    endpoints.Add(remoteHost);
    endpoints.Add(ueNodes);
    auto flowMonitor = helper.Install(endpoints);
    auto classifier = DynamicCast<Ipv4FlowClassifier>(helper.GetClassifier());
    NS_ABORT_MSG_IF(!classifier, "IPv4 classifier missing");
    std::ofstream series("traffic-generator-timeseries.csv");
    NS_ABORT_MSG_IF(!series, "Cannot write traffic time series");
    series << std::setprecision(12)
           << "time_s,ue_id,traffic_type,tx_app_bytes,rx_app_bytes\n";
    auto sample = [&]() {
      for (uint32_t i = 0; i < generators.size(); ++i) {
        series << Simulator::Now().GetSeconds() << "," << i << "," << names[i]
               << "," << generators[i]->GetTotalBytes() << ","
               << receivers[i]->GetTotalRx() << "\n";
      }
    };
    // Sample cumulative application bytes at fixed intervals, including drain.
    for (Time t = Seconds(0.1); t < Seconds(simTime); t += MilliSeconds(100)) {
      Simulator::Schedule(t, sample);
    }
    Simulator::Stop(Seconds(simTime));
    Simulator::Run();
    sample();
    series.close();
    flowMonitor->CheckForLostPackets();
    const auto stats = flowMonitor->GetFlowStats();
    std::ofstream summary("traffic-generator-summary.csv");
    NS_ABORT_MSG_IF(!summary, "Cannot write traffic summary");
    summary
        << std::setprecision(12)
        << "ue_id,traffic_type,transport,cell_id,connected,destination_port,"
        << "start_s,source_stop_s,end_s,tx_app_bytes,rx_app_bytes,app_rx_mbps,"
        << "ip_tx_packets,ip_rx_packets,ip_unreceived_packets,mean_ip_delay_"
           "ms\n";
    uint32_t working = 0;
    for (uint32_t i = 0; i < generators.size(); ++i) {
      const auto rrc = DynamicCast<NrUeNetDevice>(ueDevices.Get(i))->GetRrc();
      const bool connected = rrc->GetState() == NrUeRrc::CONNECTED_NORMALLY;
      uint64_t tx = 0, rx = 0;
      Time delay = Seconds(0);
      for (const auto &[id, flow] : stats) {
        const auto tuple = classifier->FindFlow(id);
        if (tuple.sourceAddress == remoteHostAddress &&
            tuple.destinationAddress == ueInterfaces.GetAddress(i) &&
            tuple.destinationPort == 8000 + i &&
            tuple.protocol == (transports.at(i) == "TCP" ? 6 : 17)) {
          tx += flow.txPackets;
          rx += flow.rxPackets;
          delay += flow.delaySum;
        }
      }
      const auto sent = generators[i]->GetTotalBytes();
      const auto received = receivers[i]->GetTotalRx();
      NS_ABORT_MSG_IF(rx > tx, "Invalid IP packet counts");
      const double mbps = received * 8.0 / ((simTime - startTimes.at(i)) * 1e6);
      working += connected && sent > 0 && received > 0 && rx > 0;
      summary << i << "," << names[i] << "," << transports.at(i) << ","
              << rrc->GetCellId() << "," << connected << "," << 8000 + i << ","
              << startTimes.at(i) << "," << stop << "," << simTime << ","
              << sent << "," << received << "," << mbps << "," << tx << ","
              << rx << "," << tx - rx << ",";
      if (rx) {
        summary << delay.GetSeconds() * 1000.0 / rx;
      }
      summary << "\n";
      std::cout << "[TRAFFIC] UE " << i << " | " << names[i]
                << " | App TX bytes: " << sent
                << " | App RX bytes: " << received << " | RX Mbps: " << mbps
                << " | IP TX/RX: " << tx << "/" << rx
                << " | Connected: " << connected << "\n";
    }
    summary.close();
    auto web = DynamicCast<TrafficGeneratorNgmnWeb>(generators.at(0));
    NS_ABORT_MSG_IF(!web, "Custom web generator missing");
    std::ofstream pages("web-page-bursts.csv");
    NS_ABORT_MSG_IF(!pages, "Cannot write web page records");
    pages
        << std::setprecision(12)
        << "page_id,start_s,main_object_bytes,embedded_objects,embedded_bytes,"
        << "page_bytes,send_complete_s,reading_pause_s\n";
    uint32_t pageId = 0, completed = 0;
    for (const auto &page : web->GetPages()) {
      pages << ++pageId << "," << page.start << "," << page.mainBytes << ","
            << page.objects << "," << page.embeddedBytes << ","
            << page.mainBytes + page.embeddedBytes << ",";
      if (page.completed >= 0.0) {
        pages << page.completed;
        ++completed;
      }
      pages << ",";
      if (page.readingSeconds >= 0.0) {
        pages << page.readingSeconds;
      }
      pages << "\n";
    }
    pages.close();
    flowMonitor->SerializeToXmlFile("traffic-generator-flowmon.xml", true,
                                    true);
    const bool success = working == names.size() && completed > 0;
    std::cout << "[TRAFFIC] Working generators: " << working << "/"
              << names.size() << " | Web pages generated: " << pageId
              << " | Web page bursts sent: " << completed << "\n";
    Simulator::Destroy();
    std::cout << (success ? "Traffic-generator validation passed.\n"
                          : "Traffic-generator validation incomplete; inspect "
                            "saved results.\n");
    return success ? 0 : 1;
  }

  // =====================================================
  // Baseline UDP traffic
  // =====================================================

  // Per-UE application-layer received bytes
  std::vector<uint64_t> applicationRxBytes(ueNodes.GetN(), 0);

  if (!enableMixedTraffic) {

    NS_ABORT_MSG_IF(simTime < 1.0,
                    "Baseline traffic test requires simTime >= 1 second");

    uint32_t packetSize = 1000;
    uint32_t maxPackets = enableMobility ? 1000000 : 50;
    Time packetInterval = MilliSeconds(10);

    ApplicationContainer serverApps;
    ApplicationContainer clientApps;

    // Create one downlink UDP flow for each UE
    for (uint32_t i = 0; i < ueNodes.GetN(); ++i) {
      uint16_t port = 5000 + i;

      // UDP receiver installed on the UE
      UdpServerHelper server(port);
      serverApps.Add(server.Install(ueNodes.Get(i)));

      // UDP transmitter installed on the remote host
      UdpClientHelper client(ueInterfaces.GetAddress(i), port);

      client.SetAttribute("PacketSize", UintegerValue(packetSize));

      client.SetAttribute("MaxPackets", UintegerValue(maxPackets));

      client.SetAttribute("Interval", TimeValue(packetInterval));

      clientApps.Add(client.Install(remoteHost));
    }

    // Start receivers before transmitters
    serverApps.Start(Seconds(0.1));
    clientApps.Start(Seconds(0.2));

    clientApps.Stop(Seconds(enableMobility ? simTime - 0.2 : 0.8));
    serverApps.Stop(Seconds(simTime));
  }

  else {
    // =================================================
    // Mixed application traffic
    // =================================================

    const uint16_t httpPort = 80;

    ApplicationContainer videoTxApps;
    ApplicationContainer videoRxApps;

    std::cout << "\n=== Mixed Traffic Configuration ===\n";

    // -------------------------------------------------
    // Video streaming: UE 0 and UE 1
    // -------------------------------------------------

    for (uint32_t i = 0; i < 2; ++i) {
      uint16_t port = 6000 + i;

      InetSocketAddress destination(ueInterfaces.GetAddress(i), port);

      // Install video traffic generator on remote host
      TrafficGeneratorHelper videoGenerator(
          "ns3::UdpSocketFactory", destination,
          TrafficGeneratorNgmnVideo::GetTypeId());

      videoTxApps.Add(videoGenerator.Install(remoteHost));

      // Install video receiver on UE
      PacketSinkHelper videoSink(
          "ns3::UdpSocketFactory",
          InetSocketAddress(Ipv4Address::GetAny(), port));

      ApplicationContainer installedSink = videoSink.Install(ueNodes.Get(i));

      videoRxApps.Add(installedSink);

      bool traceConnected = installedSink.Get(0)->TraceConnectWithoutContext(
          "Rx",
          MakeBoundCallback(&RecordApplicationRx, &applicationRxBytes[i]));

      NS_ABORT_MSG_IF(!traceConnected,
                      "Failed to connect video application trace");

      // Configure guaranteed and maximum bit rates
      NrGbrQosInformation qosInfo;
      qosInfo.gbrDl = videoGbr;
      qosInfo.mbrDl = videoMbr;

      NrQosFlow videoFlow(NrQosFlow::GBR_NON_CONV_VIDEO, qosInfo);

      // Classify video traffic by destination port
      Ptr<NrQosRule> videoRule = Create<NrQosRule>();

      NrQosRule::PacketFilter videoFilter;

      videoFilter.direction = NrQosRule::DOWNLINK;
      videoFilter.localPortStart = port;
      videoFilter.localPortEnd = port;

      videoRule->Add(videoFilter);

      // Additional load shares UE 0's GBR QoS flow.
      if (enableSaturation && i == 0) {
        NrQosRule::PacketFilter loadFilter;
        loadFilter.direction = NrQosRule::DOWNLINK;
        loadFilter.localPortStart = 7000;
        loadFilter.localPortEnd = 7000;
        videoRule->Add(loadFilter);
      }

      nrHelper->ActivateDedicatedQosFlow(ueDevices.Get(i), videoFlow,
                                         videoRule);

      std::cout << "UE " << i << " | Video streaming"
                << " | GBR"
                << " | BWP " << videoBwp << " | Port " << port << "\n";
    }

    // -------------------------------------------------
    // Web browsing: UE 2, UE 3 and UE 4
    // -------------------------------------------------

    InetSocketAddress httpAddress(remoteHostAddress, httpPort);

    ThreeGppHttpServerHelper httpServerHelper(httpAddress);

    ApplicationContainer httpServerApps = httpServerHelper.Install(remoteHost);

    ThreeGppHttpClientHelper httpClientHelper(httpAddress);

    ApplicationContainer httpClientApps;

    for (uint32_t i = 2; i < ueNodes.GetN(); ++i) {

      ApplicationContainer installedClient =
          httpClientHelper.Install(ueNodes.Get(i));

      httpClientApps.Add(installedClient);

      bool traceConnected = installedClient.Get(0)->TraceConnectWithoutContext(
          "Rx",
          MakeBoundCallback(&RecordApplicationRx, &applicationRxBytes[i]));

      NS_ABORT_MSG_IF(!traceConnected,
                      "Failed to connect HTTP application trace");

      // Non-guaranteed bit rate QoS flow
      NrQosFlow webFlow(NrQosFlow::NGBR_VIDEO_TCP_DEFAULT);

      Ptr<NrQosRule> webRule = Create<NrQosRule>();

      NrQosRule::PacketFilter webFilter;

      webFilter.direction = NrQosRule::BIDIRECTIONAL;
      webFilter.remotePortStart = httpPort;
      webFilter.remotePortEnd = httpPort;

      webRule->Add(webFilter);

      // Additional load shares UE 2's non-GBR QoS flow.
      if (enableSaturation && i == 2) {
        NrQosRule::PacketFilter loadFilter;
        loadFilter.direction = NrQosRule::DOWNLINK;
        loadFilter.localPortStart = 7002;
        loadFilter.localPortEnd = 7002;
        webRule->Add(loadFilter);
      }

      nrHelper->ActivateDedicatedQosFlow(ueDevices.Get(i), webFlow, webRule);

      std::cout << "UE " << i << " | HTTP web browsing"
                << " | Non-GBR"
                << " | BWP " << webBwp << " | Port " << httpPort << "\n";
    }

    // -------------------------------------------------
    // Application scheduling
    // -------------------------------------------------

    videoRxApps.Start(Seconds(0.1));
    httpServerApps.Start(Seconds(0.1));

    videoTxApps.Start(Seconds(0.5));
    httpClientApps.Start(Seconds(0.5));

    videoTxApps.Stop(Seconds(simTime - 0.2));
    httpClientApps.Stop(Seconds(simTime - 0.2));

    videoRxApps.Stop(Seconds(simTime));
    httpServerApps.Stop(Seconds(simTime));

    // Controlled UDP load, independent of the original applications.
    if (enableSaturation) {
      ApplicationContainer loadTxApps;
      ApplicationContainer loadRxApps;

      const uint32_t loadPacketSize = 1200;
      Time loadInterval =
          Seconds(loadPacketSize * 8.0 / (saturationRateMbps * 1e6));
      NS_ABORT_MSG_IF(loadInterval.IsZero(), "Load interval is too small");

      for (uint32_t i : {0u, 2u}) {
        uint16_t port = 7000 + i;

        UdpServerHelper receiver(port);
        loadRxApps.Add(receiver.Install(ueNodes.Get(i)));

        UdpClientHelper sender(ueInterfaces.GetAddress(i), port);
        sender.SetAttribute("PacketSize", UintegerValue(loadPacketSize));
        sender.SetAttribute("MaxPackets", UintegerValue(1000000));
        sender.SetAttribute("Interval", TimeValue(loadInterval));
        loadTxApps.Add(sender.Install(remoteHost));

        std::cout << "[SATURATION] UE " << i << " | "
                  << (i == 0 ? "GBR" : "Non-GBR")
                  << " | Offered load: " << saturationRateMbps << " Mbps"
                  << " | Port: " << port << "\n";
      }

      loadRxApps.Start(Seconds(0.1));
      loadTxApps.Start(Seconds(1.0));
      loadTxApps.Stop(Seconds(simTime - 0.2));
      loadRxApps.Stop(Seconds(simTime));
    }
  }

  // Install FlowMonitor on communication endpoints
  FlowMonitorHelper flowMonitorHelper;

  NodeContainer endpointNodes;
  endpointNodes.Add(remoteHost);
  endpointNodes.Add(ueNodes);

  Ptr<FlowMonitor> monitor = flowMonitorHelper.Install(endpointNodes);

  // Print radio configuration
  std::cout << "\n=== NR Radio Configuration ===\n";

  std::cout << "Central frequency: " << centralFrequency / 1e9 << " GHz\n";

  std::cout << "Total bandwidth: " << bandwidth / 1e6 << " MHz\n";

  std::cout << "Bandwidth parts: " << allBwps.size() << "\n";

  std::cout << "BWP 0 numerology: " << numerologyBwp0 << "\n";

  std::cout << "BWP 1 numerology: " << numerologyBwp1 << "\n";

  if (enableSectors) {
    std::cout << "Total site Tx power: " << gnbTxPower << " dBm\n"
              << "Total sector Tx power: " << txPowerPerCell << " dBm\n";
  } else {
    std::cout << "Total gNB Tx power: " << gnbTxPower << " dBm\n";
  }

  std::cout << "Tx power per BWP: " << txPowerPerBwp << " dBm\n";

  std::cout << "Propagation model: UMa\n";

  std::cout << "\n=== IP Configuration ===\n";

  std::cout << "Remote host: " << remoteHostAddress << "\n";

  for (uint32_t i = 0; i < ueInterfaces.GetN(); ++i) {
    std::cout << "UE " << i << ": " << ueInterfaces.GetAddress(i) << "\n";
  }

  // Print scenario information
  std::cout << "\n=== 5G NR Assignment 3 ===\n";
  std::cout << "Base stations: " << gnbNodes.GetN() << "\n";
  std::cout << "User devices: " << ueNodes.GetN() << "\n";
  std::cout << "Simulation time: " << simTime << " s\n";

  // Print gNodeB positions
  std::cout << "\nBase station positions:\n";

  for (uint32_t i = 0; i < gnbNodes.GetN(); ++i) {
    Vector pos = gnbNodes.Get(i)->GetObject<MobilityModel>()->GetPosition();

    std::cout << "gNB " << i << ": " << pos << "\n";
  }

  // Print UE positions
  std::cout << "\nUser device positions:\n";

  for (uint32_t i = 0; i < ueNodes.GetN(); ++i) {
    Vector pos = ueNodes.Get(i)->GetObject<MobilityModel>()->GetPosition();

    std::cout << "UE " << i << ": " << pos << "\n";
  }

  // Execute the simulation

  // Periodically monitor the moving UE
  if (enableMobility) {
    auto mobility = ueNodes.Get(4)->GetObject<MobilityModel>();

    auto ue = DynamicCast<NrUeNetDevice>(ueDevices.Get(4));

    auto rrc = ue->GetRrc();

    for (double t = 0.5; t < simTime; t += 0.5) {
      Simulator::Schedule(Seconds(t), [mobility, rrc]() {
        Vector pos = mobility->GetPosition();

        std::cout << "[UE 4]"
                  << " Time: " << Simulator::Now().GetSeconds()
                  << " s | Position: " << pos << " | Cell: " << rrc->GetCellId()
                  << " | RRC state: " << rrc->GetState() << "\n";
      });
    }
  }

  // Collect data resource allocation on the shared BWP.
  std::ofstream slotUsageFile;

  if (enableSaturation) {
    slotUsageFile.open("slot-usage.csv");
    NS_ABORT_MSG_IF(!slotUsageFile.is_open(), "Cannot open slot usage file");

    slotUsageFile << std::setprecision(10);
    slotUsageFile << "time_s,cell_id,bwp_id,scheduled_ues,"
                  << "used_reg,used_symbols,available_rb,available_symbols\n";

    auto phy = NrHelper::GetGnbPhy(gnbDevices.Get(0), videoBwp);
    bool connected = phy->TraceConnectWithoutContext(
        "SlotDataStats", MakeBoundCallback(&RecordSlotUsage, &slotUsageFile));
    NS_ABORT_MSG_IF(!connected, "Failed to connect slot usage trace");
    std::cout << "[TRACE] Slot resource allocation enabled\n";
  }

  // Sample cumulative FlowMonitor reception counters. Differences between
  // successive snapshots give packet-weighted delay within each RX window.
  // All remote-host-to-UE TCP/UDP IP flows are included, including ACKs.
  std::ofstream delayFile;
  std::vector<uint64_t> previousRx(ueNodes.GetN(), 0);
  std::vector<Time> previousDelay(ueNodes.GetN(), Seconds(0));
  Time previousSample = Seconds(0);
  auto delayClassifier =
      DynamicCast<Ipv4FlowClassifier>(flowMonitorHelper.GetClassifier());

  auto sampleDelay = [&]() {
    Time now = Simulator::Now();
    std::vector<uint64_t> received(ueNodes.GetN(), 0);
    std::vector<Time> delay(ueNodes.GetN(), Seconds(0));
    for (const auto &[flowId, stats] : monitor->GetFlowStats()) {
      auto tuple = delayClassifier->FindFlow(flowId);
      if (tuple.sourceAddress != remoteHostAddress ||
          (tuple.protocol != 6 && tuple.protocol != 17)) {
        continue;
      }
      for (uint32_t i = 0; i < ueInterfaces.GetN(); ++i) {
        if (tuple.destinationAddress == ueInterfaces.GetAddress(i)) {
          received[i] += stats.rxPackets;
          delay[i] += stats.delaySum;
          break;
        }
      }
    }
    for (uint32_t i = 0; i < ueNodes.GetN(); ++i) {
      NS_ABORT_MSG_IF(received[i] < previousRx[i] ||
                          delay[i] < previousDelay[i],
                      "FlowMonitor counters decreased unexpectedly");
      uint64_t count = received[i] - previousRx[i];
      double sumMs = (delay[i] - previousDelay[i]).GetSeconds() * 1000.0;
      auto ue = DynamicCast<NrUeNetDevice>(ueDevices.Get(i));
      delayFile << previousSample.GetSeconds() << "," << now.GetSeconds() << ","
                << i << "," << ue->GetRrc()->GetCellId() << "," << count << ","
                << sumMs << ",";
      if (count > 0) {
        delayFile << sumMs / count;
      }
      delayFile << "\n";
      previousRx[i] = received[i];
      previousDelay[i] = delay[i];
    }
    previousSample = now;
  };

  if (enableDelayTraces) {
    Time interval = Seconds(delayInterval);
    NS_ABORT_MSG_IF(interval <= Seconds(0), "Delay interval rounds to zero");
    NS_ABORT_MSG_IF(!delayClassifier, "IPv4 FlowMonitor classifier not found");
    delayFile.open("ue-delay-over-time.csv");
    NS_ABORT_MSG_IF(!delayFile.is_open(), "Cannot open delay output file");
    delayFile << std::setprecision(15);
    delayFile << "window_start_s,window_end_s,ue_id,cell_id_at_end,"
              << "rx_packets,delay_sum_ms,mean_delay_ms\n";
    for (Time t = interval; t < Seconds(simTime); t += interval) {
      Simulator::Schedule(t, sampleDelay);
    }
    std::cout << "[TRACE] Per-UE IP delay sampling enabled (" << delayInterval
              << " s)\n";
  }

  Simulator::Stop(Seconds(simTime));
  Simulator::Run();

  // Capture the last (possibly shorter) window after all executed events.
  if (enableDelayTraces && Simulator::Now() > previousSample) {
    sampleDelay();
  }
  if (delayFile.is_open()) {
    delayFile.close();
  }

  // Check UE connection states before destroying
  // the simulation objects
  std::cout << "\n=== UE Connection Status ===\n";

  for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
    auto ue = DynamicCast<NrUeNetDevice>(ueDevices.Get(i));

    auto rrc = ue->GetRrc();

    bool connected = rrc->GetState() == NrUeRrc::CONNECTED_NORMALLY;

    std::cout << "UE " << i << " | Cell ID: " << rrc->GetCellId()
              << " | Status: " << (connected ? "CONNECTED" : "NOT CONNECTED")
              << " | RNTI: " << rrc->GetRnti() << "\n";
  }

  // =====================================================
  // End-to-end flow statistics
  // =====================================================

  monitor->CheckForLostPackets();

  Ptr<Ipv4FlowClassifier> classifier =
      DynamicCast<Ipv4FlowClassifier>(flowMonitorHelper.GetClassifier());

  auto flowStats = monitor->GetFlowStats();

  std::cout << "\n=== Downlink Performance Results ===\n";

  for (const auto &[flowId, stats] : flowStats) {
    auto tuple = classifier->FindFlow(flowId);

    // Analyze downlink traffic from the remote server
    if (tuple.sourceAddress != remoteHostAddress) {
      continue;
    }

    uint32_t ueId = ueNodes.GetN();

    // Identify the receiving UE using its IP address
    for (uint32_t i = 0; i < ueInterfaces.GetN(); ++i) {
      if (tuple.destinationAddress == ueInterfaces.GetAddress(i)) {
        ueId = i;
        break;
      }
    }

    if (ueId == ueNodes.GetN()) {
      continue;
    }

    std::string trafficType = "Baseline UDP";

    if (enableMixedTraffic) {
      if (enableSaturation && tuple.protocol == 17 && ueId == 0 &&
          tuple.destinationPort == 7000) {
        trafficType = "Saturation GBR";
      } else if (enableSaturation && tuple.protocol == 17 && ueId == 2 &&
                 tuple.destinationPort == 7002) {
        trafficType = "Saturation Non-GBR";
      } else if (tuple.protocol == 17 && ueId < 2 &&
                 tuple.destinationPort == 6000 + ueId) {
        trafficType = "Video GBR";
      } else if (tuple.protocol == 6 && ueId >= 2 && tuple.sourcePort == 80) {
        trafficType = "HTTP Non-GBR";
      } else {
        continue;
      }
    } else {
      if (tuple.protocol != 17 || tuple.destinationPort != 5000 + ueId) {
        continue;
      }
    }

    std::cout << "\nTraffic type: " << trafficType << "\n";

    if (enableMixedTraffic) {
      double trafficDuration = (trafficType == "Saturation GBR" ||
                                trafficType == "Saturation Non-GBR")
                                   ? simTime - 1.0
                                   : simTime - 0.5;

      double throughputMbps = stats.rxBytes * 8.0 / trafficDuration / 1e6;

      std::cout << "IP throughput: " << throughputMbps << " Mbps\n";
    }

    double lossPercent = 0.0;

    if (stats.txPackets > 0) {
      lossPercent =
          100.0 * (stats.txPackets - stats.rxPackets) / stats.txPackets;
    }

    std::cout << "\nUE " << ueId << "\n";
    std::cout << "Destination: " << tuple.destinationAddress << "\n";

    std::cout << "Tx packets: " << stats.txPackets << "\n";

    std::cout << "Rx packets: " << stats.rxPackets << "\n";

    std::cout << "Unreceived packets: " << stats.txPackets - stats.rxPackets
              << "\n";

    std::cout << "Unreceived percentage: " << lossPercent << " %\n";

    if (stats.rxPackets > 0) {
      double meanDelay = stats.delaySum.GetSeconds() * 1000.0 / stats.rxPackets;

      std::cout << "Mean delay: " << meanDelay << " ms\n";
    } else {
      std::cout << "Mean delay: N/A\n";
    }
  }

  if (enableSectors) {
    std::vector<uint64_t> tx(ueDevices.GetN(), 0), rx(ueDevices.GetN(), 0);
    for (const auto &[flowId, stats] : flowStats) {
      const auto tuple = classifier->FindFlow(flowId);
      if (tuple.sourceAddress != remoteHostAddress || tuple.protocol != 17) {
        continue;
      }
      for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
        if (tuple.destinationAddress == ueInterfaces.GetAddress(i) &&
            tuple.destinationPort == 5000 + i) {
          tx[i] += stats.txPackets;
          rx[i] += stats.rxPackets;
        }
      }
    }
    std::ofstream results("sector-attachments.csv");
    NS_ABORT_MSG_IF(!results.is_open(), "Cannot open sector attachment file");
    results << "ue_id,site_id,sector_id,expected_cell_id,actual_cell_id,"
            << "connected,matched_cell,tx_packets,rx_packets\n";
    uint32_t matched = 0, delivered = 0;
    for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
      const auto c = scenario.GetCellIndex(i);
      const auto expected =
          DynamicCast<NrGnbNetDevice>(gnbDevices.Get(c))->GetCellId();
      auto rrc = DynamicCast<NrUeNetDevice>(ueDevices.Get(i))->GetRrc();
      const bool connected = rrc->GetState() == NrUeRrc::CONNECTED_NORMALLY;
      const bool correct = connected && rrc->GetCellId() == expected;
      matched += correct;
      delivered += correct && rx[i] > 0;
      results << i << "," << scenario.GetSiteIndex(c) << ","
              << scenario.GetSectorIndex(c) << "," << expected << ","
              << rrc->GetCellId() << "," << connected << "," << correct << ","
              << tx[i] << "," << rx[i] << "\n";
    }
    std::cout << "[SECTORS] Correctly connected UEs: " << matched << "/"
              << ueDevices.GetN()
              << " | Correctly connected with received UDP: " << delivered
              << "/" << ueDevices.GetN() << "\n";
  }

  // Save detailed flow statistics
  monitor->SerializeToXmlFile(
      enableMixedTraffic
          ? "mixed-flowmon.xml"
          : (enableMobility ? "mobility-flowmon.xml" : "baseline-flowmon.xml"),
      true, true);

  // =====================================================
  // Application-layer throughput
  // =====================================================

  if (enableMixedTraffic) {
    std::ofstream appFile("application-throughput.csv");

    NS_ABORT_MSG_IF(!appFile.is_open(),
                    "Cannot open application throughput file");

    appFile << std::setprecision(10);

    appFile << "ue_id,traffic_type,rx_bytes,"
            << "duration_s,throughput_mbps\n";

    // Common observation window, including drain time
    double observationDuration = simTime - 0.5;

    std::cout << "\n=== Application Throughput ===\n";

    for (uint32_t i = 0; i < ueNodes.GetN(); ++i) {
      double throughputMbps =
          applicationRxBytes[i] * 8.0 / observationDuration / 1e6;

      std::string trafficType = i < 2 ? "Video" : "HTTP";

      std::cout << "UE " << i << " | " << trafficType
                << " | Rx bytes: " << applicationRxBytes[i]
                << " | Throughput: " << throughputMbps << " Mbps\n";

      appFile << i << "," << trafficType << "," << applicationRxBytes[i] << ","
              << observationDuration << "," << throughputMbps << "\n";
    }
  }

  Simulator::Destroy();

  if (accessFile.is_open()) {
    accessFile.close();
  }

  if (slotUsageFile.is_open()) {
    slotUsageFile.close();
  }

  if (enableMobility) {
    rsrpFile.close();
    sinrFile.close();

    std::cout << "\nRadio measurement files saved.\n";
  }

  std::cout << "\nSimulation completed successfully.\n";

  return 0;
}
