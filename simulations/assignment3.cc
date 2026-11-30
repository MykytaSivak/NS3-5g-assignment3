#include "ns3/antenna-module.h"
#include "ns3/core-module.h"
#include "ns3/internet-module.h"
#include "ns3/mobility-module.h"
#include "ns3/network-module.h"
#include "ns3/nr-module.h"

#include <cmath>
#include <iostream>

using namespace ns3;

int main(int argc, char *argv[]) {
  // Simulation parameters
  uint32_t numUes = 5;
  double simTime = 10.0;

  // Network geometry
  double interSiteDistance = 300.0;

  // NR radio parameters
  double centralFrequency = 28e9;
  double bandwidth = 100e6;
  double gnbTxPower = 30.0;

  uint32_t numerologyBwp0 = 2;
  uint32_t numerologyBwp1 = 3;

  // Command-line arguments
  CommandLine cmd(__FILE__);

  cmd.AddValue("numUes", "Number of user devices", numUes);
  cmd.AddValue("simTime", "Simulation duration in seconds", simTime);

  cmd.AddValue("isd", "Inter-site distance in meters", interSiteDistance);

  cmd.AddValue("frequency", "Central frequency in Hz", centralFrequency);

  cmd.AddValue("bandwidth", "Total bandwidth in Hz", bandwidth);

  cmd.AddValue("txPower", "Total gNodeB Tx power in dBm", gnbTxPower);

  cmd.AddValue("numerologyBwp0", "Numerology of BWP 0", numerologyBwp0);

  cmd.AddValue("numerologyBwp1", "Numerology of BWP 1", numerologyBwp1);

  cmd.Parse(argc, argv);

  // Reproducible random number generation
  RngSeedManager::SetSeed(1);
  RngSeedManager::SetRun(1);

  // Create the hexagonal network topology
  HexagonalGridScenarioHelper scenario;

  // Apply the default UMa scenario parameters first
  scenario.SetScenarioParameters("UMa");

  // Override the default geometry
  scenario.SetSectorization(HexagonalGridScenarioHelper::SINGLE);

  scenario.m_isd = interSiteDistance;
  scenario.SetNumRings(1);
  scenario.SetUtNumber(numUes);

  scenario.AssignStreams(1);
  scenario.CreateScenario();

  // Retrieve base stations and user devices
  NodeContainer gnbNodes = scenario.GetBaseStations();
  NodeContainer ueNodes = scenario.GetUserTerminals();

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

  // Configure the 3GPP Urban Macro propagation channel
  channelHelper->ConfigureFactories("UMa", "Default", "ThreeGpp");

  channelHelper->SetPathlossAttribute("ShadowingEnabled", BooleanValue(true));

  channelHelper->SetChannelConditionModelAttribute(
      "UpdatePeriod", TimeValue(MilliSeconds(100)));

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

  nrHelper->SetGnbAntennaAttribute(
      "AntennaElement", PointerValue(CreateObject<IsotropicAntennaModel>()));

  // Configure UE antenna arrays
  nrHelper->SetUeAntennaAttribute("NumRows", UintegerValue(2));

  nrHelper->SetUeAntennaAttribute("NumColumns", UintegerValue(4));

  nrHelper->SetUeAntennaAttribute(
      "AntennaElement", PointerValue(CreateObject<IsotropicAntennaModel>()));

  // Install NR network devices
  NetDeviceContainer gnbDevices = nrHelper->InstallGnbDevice(gnbNodes, allBwps);

  NetDeviceContainer ueDevices = nrHelper->InstallUeDevice(ueNodes, allBwps);

  // Divide total Tx power equally between two BWPs
  double txPowerPerBwp = gnbTxPower - 10.0 * std::log10(2.0);

  // Configure both BWPs on every gNodeB
  for (uint32_t i = 0; i < gnbDevices.GetN(); ++i) {
    Ptr<NrGnbPhy> phy0 = NrHelper::GetGnbPhy(gnbDevices.Get(i), 0);

    Ptr<NrGnbPhy> phy1 = NrHelper::GetGnbPhy(gnbDevices.Get(i), 1);

    phy0->SetAttribute("Numerology", UintegerValue(numerologyBwp0));

    phy1->SetAttribute("Numerology", UintegerValue(numerologyBwp1));

    phy0->SetTxPower(txPowerPerBwp);
    phy1->SetTxPower(txPowerPerBwp);
  }

  // =====================================================
  // Core network and IP configuration
  // =====================================================

  // Create the remote host connected to the EPC
  auto [remoteHost, remoteHostAddress] =
      epcHelper->SetupRemoteHost("10Gb/s", 2500, MilliSeconds(1));

  // Install the Internet protocol stack on the UEs
  InternetStackHelper internet;
  internet.Install(ueNodes);

  // Assign IPv4 addresses to the UEs
  Ipv4InterfaceContainer ueInterfaces =
      epcHelper->AssignUeIpv4Address(ueDevices);

  // Request initial attachment to the closest gNodeB
  nrHelper->AttachToClosestGnb(ueDevices, gnbDevices);

  // Print radio configuration
  std::cout << "\n=== NR Radio Configuration ===\n";

  std::cout << "Central frequency: " << centralFrequency / 1e9 << " GHz\n";

  std::cout << "Total bandwidth: " << bandwidth / 1e6 << " MHz\n";

  std::cout << "Bandwidth parts: " << allBwps.size() << "\n";

  std::cout << "BWP 0 numerology: " << numerologyBwp0 << "\n";

  std::cout << "BWP 1 numerology: " << numerologyBwp1 << "\n";

  std::cout << "Total gNB Tx power: " << gnbTxPower << " dBm\n";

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
  Simulator::Stop(Seconds(simTime));
  Simulator::Run();

  // Check UE connection states before destroying
  // the simulation objects
  std::cout << "\n=== UE Connection Status ===\n";

  for (uint32_t i = 0; i < ueDevices.GetN(); ++i) {
    auto ue = DynamicCast<NrUeNetDevice>(ueDevices.Get(i));

    auto rrc = ue->GetRrc();

    bool connected = rrc->GetState() == NrUeRrc::CONNECTED_NORMALLY;

    std::cout << "UE " << i << " | Cell ID: " << rrc->GetCellId()
              << " | Status: " << (connected ? "CONNECTED" : "NOT CONNECTED")
              << "\n";
  }

  Simulator::Destroy();

  std::cout << "\nSimulation completed successfully.\n";

  return 0;
}
